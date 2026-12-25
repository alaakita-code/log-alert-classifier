import copy

import pytest
import yaml

from lac.pipeline import DEFAULT_RULES, aggregate, classify, fingerprint, load_rules, prioritize, run


def rec(ts, host="TPE-A03-RTR01", code="LINK-3-UPDOWN", msg="Interface Gi0/1, changed state to down",
        base="ERROR"):
    return {"ts": ts, "timestamp": f"t{ts}", "host": host, "source_type": "network", "base_level": base,
            "error_code": code, "message": msg, "raw": msg}


def test_rule_raises_level_but_never_lowers(cfg):
    assert classify(rec(0), cfg)["level"] == "CRITICAL"
    change = classify(rec(0, code="SYS-5-CONFIG_I", msg="Configured from console", base="ERROR"), cfg)
    assert change["rule_id"] == "E-CFG-001" and change["level"] == "ERROR"


def test_unmatched_line_keeps_base_level_and_gets_fingerprint(cfg):
    out = classify(rec(0, code="", msg="worker 12 heartbeat from 10.0.0.5", base="INFO"), cfg)
    assert out["level"] == "INFO" and out["category"] == "unclassified"
    assert out["signature"] == "worker # heartbeat from #"
    assert fingerprint("worker 99 heartbeat from 10.9.9.9") == out["signature"]


def test_site_id_from_host_and_fallback(cfg):
    assert classify(rec(0), cfg)["site_id"] == "TPE-A03"
    assert classify(rec(0, host="TPE-OSS-APP01"), cfg)["site_id"] == "TPE-OSS-APP01"


@pytest.mark.parametrize("gap,expected", [(299, 1), (300, 2), (301, 2)])
def test_dedup_window_boundary(cfg, gap, expected):
    events = aggregate([classify(rec(1000), cfg), classify(rec(1000 + gap), cfg)], cfg)
    assert len(events) == expected


def test_dedup_window_is_anchored_at_first_occurrence(cfg):
    # 每 200 秒一筆：0、200 同窗；400 已超出首筆起算的 300 秒，另開事件
    events = aggregate([classify(rec(t), cfg) for t in (0, 200, 400, 600)], cfg)
    assert [e["count"] for e in events] == [2, 2]


def test_dedup_separates_hosts_and_errors(cfg):
    recs = [rec(0), rec(1, host="TPE-A03-SW02"), rec(2, code="SYS-3-CPUHOG", msg="Task ran long")]
    assert len(aggregate([classify(r, cfg) for r in recs], cfg)) == 3


def test_aggregated_event_keeps_highest_level(cfg):
    up = rec(5, msg="Interface Gi0/1, changed state to up", base="ERROR")
    events = aggregate([classify(up, cfg), classify(rec(10), cfg)], cfg)
    assert len(events) == 1 and events[0]["level"] == "CRITICAL" and events[0]["count"] == 2


def test_priority_score_components(cfg):
    recs = [rec(t) for t in range(0, 120, 10)] + [rec(30, host="TPE-A03-SW02", code="LINEPROTO-5-UPDOWN")]
    events, _ = run(recs, cfg)
    top = events[0]
    # 嚴重度 100＋頻率 min(30, 10×log2(12)=36)＋影響範圍（site 16＋關聯設備 1 台 8）
    assert (top["host"], top["score_severity"], top["score_frequency"], top["score_scope"]) == (
        "TPE-A03-RTR01", 100, 30, 24)
    assert top["priority_score"] == 154 and top["priority"] == "P1" and top["rank"] == 1
    assert top["related_hosts"] == ["TPE-A03-SW02"]


def test_priority_order_severity_then_frequency(cfg):
    recs = ([rec(0, host="H1", code="", msg="request done", base="INFO")] * 1
            + [rec(t, host="H2", code="DB-1001", msg="database timeout") for t in range(8)]
            + [rec(0, host="H3", code="DB-1001", msg="database timeout")])
    events, _ = run(recs, cfg)
    assert [e["host"] for e in events] == ["H2", "H3", "H1"]


def test_related_hosts_require_same_site_and_time_overlap(cfg):
    far = rec(5000, host="TPE-A03-SW02", code="LINEPROTO-5-UPDOWN")
    other_site = rec(0, host="KHH-D02-RTR01")
    events = prioritize(aggregate([classify(r, cfg) for r in (rec(0), far, other_site)], cfg), cfg)
    assert all(e["related_hosts"] == [] for e in events)


def test_annotation_is_marked_advisory(cfg):
    events, _ = run([rec(0), rec(1, code="", msg="odd thing happened", base="WARNING")], cfg)
    assert all(e["advisory"] and e["summary_source"] == "rule" for e in events)
    assert "傳輸" in events[0]["possible_cause"] and "尚無對應規則" in events[1]["possible_cause"]


def test_invalid_rules_are_rejected(tmp_path):
    base = yaml.safe_load(DEFAULT_RULES.read_text(encoding="utf-8"))
    for mutate, text in (
        (lambda c: c["event_rules"].append(copy.deepcopy(c["event_rules"][0])), "重複"),
        (lambda c: c["event_rules"][0].pop("action"), "缺少欄位"),
        (lambda c: c["event_rules"][0].update(min_level="FATAL"), "min_level"),
    ):
        broken = copy.deepcopy(base)
        mutate(broken)
        path = tmp_path / "rules.yaml"
        path.write_text(yaml.safe_dump(broken, allow_unicode=True), encoding="utf-8")
        with pytest.raises(ValueError, match=text):
            load_rules(path)
