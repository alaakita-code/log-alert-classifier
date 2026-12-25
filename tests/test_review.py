"""人工判斷流程：列入清單、匯入判斷、累積門檻、觀察、自動分類與退回。"""
import csv
from datetime import datetime, timedelta, timezone

import pytest

from lac import evaluate, outputs, review
from lac.cli import main
from lac.pipeline import load_rules
from lac.samples import write_samples
from lac.service import analyze_texts

T0 = datetime(2026, 12, 26, tzinfo=timezone.utc)
SIGNATURE = "fan speed sensor reading lost on slot #"


@pytest.fixture
def rules(tmp_path):
    """獨立的規則目錄，避免測試改動專案的 learned.yaml。"""
    source = review.Path(__file__).resolve().parents[1] / "config" / "rules.yaml"
    target = tmp_path / "config" / "rules.yaml"
    target.parent.mkdir()
    target.write_bytes(source.read_bytes())
    return target


def analyze(cfg, start, count, level="WARNING", hosts=2):
    lines = [f"2026-12-01 {i // 60:02}:{i % 60:02}:00 {level} [NODE{i % hosts}] fan speed sensor reading lost on slot {i}"
             for i in range(start, start + count)]
    cfg = {**cfg, "dedup_window_seconds": 1}
    return analyze_texts({"a.log": "\n".join(lines)}, cfg, year=2026)["events"]


def decide(events, tmp_path, cfg, category="hardware", reviewer="tester", now=T0, encoding="utf-8-sig", note=""):
    """模擬人員填寫清單後匯入。"""
    queue, ledger = tmp_path / "queue.csv", tmp_path / "decisions.csv"
    review.write_queue(events, queue)
    rows = list(csv.DictReader(queue.open(encoding="utf-8-sig", newline="")))
    with queue.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, review.QUEUE_COLUMNS)
        writer.writeheader()
        writer.writerows({**r, "human_category": category, "reviewer": reviewer, "note": note} for r in rows)
    return review.import_decisions(queue, ledger, cfg, now), ledger


def state(ledger, cfg):
    return review.status(review.load_ledger(ledger), cfg)[0]


def test_only_unmatched_warning_or_above_needs_review(cfg):
    assert {e["review_reason"] for e in analyze(cfg, 0, 3)} == {review.UNMATCHED}
    assert {e["review_reason"] for e in analyze(cfg, 0, 3, level="INFO")} == {""}


def test_spot_check_picks_the_same_classified_events_every_time(cfg, tmp_path):
    texts = {p.name: p.read_text(encoding="utf-8") for p in write_samples(tmp_path)}
    picks = [[e["event_id"] for e in analyze_texts(texts, cfg, year=2026)["events"]
              if e["review_reason"] == review.SPOT_CHECK] for _ in range(2)]
    assert picks[0] == picks[1] and len(picks[0]) == 2
    off = {**cfg, "review": {**cfg["review"], "spot_check_percent": 0}}
    assert not any(e["review_reason"] == review.SPOT_CHECK for e in analyze_texts(texts, off, year=2026)["events"])


def test_repeated_import_counts_once_and_conflict_keeps_the_original(cfg, tmp_path):
    events = analyze(cfg, 0, 3)
    assert decide(events, tmp_path, cfg)[0]["added"] == 3
    assert decide(events, tmp_path, cfg)[0]["repeated"] == 3
    result, ledger = decide(events, tmp_path, cfg, category="power")
    assert len(result["conflicts"]) == 3 and state(ledger, cfg)["category"] == "hardware"
    assert state(ledger, cfg)["cases"] == 3


@pytest.mark.parametrize("category, reviewer, expected", [("typo", "tester", "typo"), ("power", " ", "reviewer")])
def test_invalid_row_rejects_the_whole_file(cfg, tmp_path, category, reviewer, expected):
    with pytest.raises(review.ReviewError, match=expected):
        decide(analyze(cfg, 0, 3), tmp_path, cfg, category=category, reviewer=reviewer)
    assert not (tmp_path / "decisions.csv").exists()


def test_blank_rows_are_skipped_and_excel_encoding_is_accepted(cfg, tmp_path):
    assert decide(analyze(cfg, 0, 3), tmp_path, cfg, category="")[0] == {
        "added": 0, "blank": 3, "repeated": 0, "conflicts": []}
    _, ledger = decide(analyze(cfg, 0, 3), tmp_path, cfg, encoding="cp950", note="風扇感測器")
    assert review.load_ledger(ledger)[0]["note"] == "風扇感測器"


@pytest.mark.parametrize("count, hosts, wrong, ready", [
    (19, 2, 0, ""), (20, 2, 0, "observe"), (20, 1, 0, ""), (20, 2, 1, "observe"), (20, 2, 2, "")])
def test_promotion_thresholds(cfg, tmp_path, count, hosts, wrong, ready):
    events = analyze(cfg, 0, count, hosts=hosts)
    if wrong:
        decide(events[:wrong], tmp_path, cfg, category="power")
    _, ledger = decide(events[wrong:], tmp_path, cfg)
    assert state(ledger, cfg)["ready"] == ready


def test_human_decisions_become_automatic_only_after_observation(rules, tmp_path):
    target = rules.with_name("learned.yaml")
    cfg = load_rules(rules)
    _, ledger = decide(analyze(cfg, 0, 20), tmp_path, cfg)

    def approve(mode, hours):
        return review.approve(SIGNATURE, mode, "lead", review.load_ledger(ledger), cfg, target,
                              T0 + timedelta(hours=hours))

    with pytest.raises(review.ReviewError, match="enforce"):
        approve("enforce", 1)                                      # 不可略過觀察
    approve("observe", 1)
    cfg = load_rules(rules)
    observed = analyze(cfg, 100, 5)
    assert {(e["category"], e["review_reason"]) for e in observed} == {("unclassified", review.UNMATCHED)}
    with pytest.raises(review.ReviewError, match="觀察中"):
        approve("enforce", 2)
    decide(observed, tmp_path, cfg, now=T0 + timedelta(hours=2))
    approve("enforce", 3)

    cfg = load_rules(rules)
    automatic = analyze(cfg, 200, 10)
    assert {(e["category"], e["rule_id"], e["level"]) for e in automatic} == {
        ("hardware", review.learned_id(SIGNATURE), "WARNING")}
    checked = [e for e in automatic if e["review_reason"]]
    assert [e["review_reason"] for e in checked] == [review.SPOT_CHECK]

    decide(automatic, tmp_path, cfg, category="power", now=T0 + timedelta(hours=4))
    assert "應停用" in state(ledger, cfg)["state"]
    approve("off", 5)
    assert {e["category"] for e in analyze(load_rules(rules), 200, 3)} == {"unclassified"}


def test_cli_writes_queue_and_reports_status(tmp_path, capsys):
    files = [str(p) for p in write_samples(tmp_path / "samples")]
    out, ledger = tmp_path / "out", tmp_path / "decisions.csv"
    assert main(["analyze", *files, "--out", str(out), "--year", "2026"]) == 0
    assert "待人工處理：3 筆，另抽查 2 筆" in capsys.readouterr().out
    assert "待人工處理（無法辨識 3 筆，抽查 2 筆）" in (out / "report.html").read_text(encoding="utf-8")
    common = ["--ledger", str(ledger)]
    assert main(["review", "import", "--file", str(out / "review_queue.csv"), *common]) == 0
    assert main(["review", "status", *common]) == 0
    assert "尚無人工判斷紀錄" in capsys.readouterr().out
    assert main(["review", "approve", "--signature", "x", "--mode", "observe", "--by", "lead", *common]) == 2


def test_review_block_escapes_log_content(cfg):
    events = analyze(cfg, 0, 1)
    events[0]["sample_message"] = "<script>alert(1)</script>"
    assert "<script>" not in outputs._review_block(events)


def test_core_disconnect_logged_as_info_is_raised_to_critical(cfg):
    line = "2026-12-01 08:00:00 INFO [AMF01] gNB-N2[10.20.0.11] connection refused!!!"
    event = analyze_texts({"a.log": line}, cfg, year=2026)["events"][0]
    assert (event["level"], event["category"]) == ("CRITICAL", "transmission")


def test_normal_core_messages_do_not_match_any_rule(cfg):
    rows = evaluate.load_labels("data/eval/labels_holdout.csv", cfg)
    predicted = evaluate.predict_rules(rows, cfg)
    assert {predicted[r["id"]] for r in rows if r["expected_category"] == "other"} == {"other"}
