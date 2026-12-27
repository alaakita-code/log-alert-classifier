import json
import random
from datetime import datetime, timedelta

import pytest

from conftest import TZ
from lac import evidence, outputs
from lac.cli import main
from lac.parsers import parse_line
from lac.pipeline import classify
from lac.samples import FILES
from lac.service import analyze_texts

DECOY, ROOT = 801, 12001


def flood(total=50_000):
    """較早的無關錯誤（DECOY）＋根因（ROOT）＋大量連鎖錯誤；位置固定，供比對。"""
    start, rows = datetime(2026, 1, 5, 8), []
    for n in range(1, total + 1):
        ts = (start + timedelta(milliseconds=137 * n)).strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
        if n == DECOY:
            text = "ERROR [ntp] host=TPE-A09-GNB01 ntp query expired server=192.0.2.8"
        elif n == ROOT:
            text = "ERROR [trx] host=TPE-A03-RTR01 code=TX-7203 gateway 192.0.2.1 unreachable"
        elif n == ROOT + 2:
            text = "ERROR [trx] host=TPE-A03-RTR01 login rejected access_token=Demo0nly peer 192.0.2.1"
        elif n > ROOT and n % 5 == 0:
            text = f"ERROR [ran] host=TPE-A03-GNB0{n // 5 % 3 + 1} S1 setup expired after 30s req={n}"
        else:
            text = f"INFO [kpi] host=TPE-A03-GNB01 sample seq={n}"
        rows.append(f"{ts} {text}")
    return "\n".join(rows)


@pytest.fixture(scope="module")
def big(cfg):
    sources = {"app.log": flood()}
    return evidence.build(analyze_texts(sources, cfg, year=2026), sources), sources


def test_root_cause_is_kept_despite_earlier_unrelated_error(big):
    data, _ = big
    assert [h for w in data["slices"] for h in w["hits"]] == [DECOY, ROOT, ROOT + 2]
    assert [(w["start"], w["end"]) for w in data["slices"]] == [(793, 809), (11993, 12011)]


def test_bundle_is_small_ordered_and_masked(big):
    data, _ = big
    text = evidence.to_markdown(data)
    assert len(text.splitlines()) <= 120
    assert "Demo0nly" not in text and "192.0.2." not in text
    # 相同位址使用相同代號，仍可看出是同一對象
    assert "gateway <ADDR2> unreachable" in text and "peer <ADDR2>" in text
    seen = [row["first_seen"] for row in data["timeline"]]
    assert seen == sorted(seen)
    assert data["omitted_events"] > 0 and f"未列出的警告以上事件：{data['omitted_events']} 筆" in text


def test_references_point_to_the_original_lines(cfg):
    """隨機打散多個檔案，事件的首末行號都要能回到同設備、同特徵的原始行。"""
    rng = random.Random(7)
    pool = [line for build in FILES.values() for line in build().splitlines()] + ["broken line", ""]
    for _ in range(30):
        sources = {f"f{i}.log": "\n".join(rng.choices(pool, k=rng.randint(1, 80))) for i in range(3)}
        result = analyze_texts(sources, cfg, year=2026)
        for ev in result["events"]:
            for ref, seen in ((ev["first_ref"], ev["first_seen"]), (ev["last_ref"], ev["last_seen"])):
                name, number = ref.rsplit(":L", 1)
                rec = classify(parse_line(sources[name].splitlines()[int(number) - 1], 2026, TZ), cfg)
                assert (rec["host"], rec["signature"], rec["timestamp"]) == (ev["host"], ev["signature"], seen)
        data = evidence.build(result, sources)
        for ref in data["refs"]:
            name, number = ref.rsplit(":L", 1)
            assert 1 <= int(number) <= len(sources[name].splitlines())


def test_slices_are_not_used_up_by_one_repeated_error(cfg):
    rows = [f"2026-01-05 08:00:{n:02d} ERROR [ran] host=GNB{n} link lost" for n in range(9)]
    rows.append("2026-01-05 08:01:00 ERROR [core] host=AMF1 registration rejected")
    sources = {"a.log": "\n".join(rows)}
    data = evidence.build(analyze_texts(sources, cfg, year=2026), sources)
    assert [h for w in data["slices"] for h in w["hits"]] == [1, 10]


def test_unparsed_lines_and_log_text_cannot_break_format(cfg):
    rows = ["2026-01-05 08:00:00 ERROR [a] host=H1 bad | ~~~ value", "~~~", "Traceback (most recent call last):"]
    sources = {"a.log": "\n".join(rows)}
    data = evidence.build(analyze_texts(sources, cfg, year=2026), sources)
    text = evidence.to_markdown(data)
    assert "bad \\| ~~~ value" in text and "a.log:L3: Traceback" in text
    assert sum(line.startswith("~~~") for line in text.splitlines()) == 4


def test_no_error_and_empty_input(cfg):
    for body in ("", "2026-01-05 08:00:00 INFO [a] host=H1 ok"):
        data = evidence.build(analyze_texts({"a.log": body}, cfg, year=2026), {"a.log": body})
        assert data["refs"] == [] and "沒有 ERROR 以上的事件" in evidence.to_markdown(data)


ONE = {"sources": ["app.log"], "refs": ["app.log:L10", "app.log:L12"]}
TWO = {"sources": ["app.log", "L3 核心.log"], "refs": ["app.log:L10", "L3 核心.log:L5"]}
TAIL = "｜驗證指令：ping -c 3 <ADDR1>"


@pytest.mark.parametrize("answer,data,problems", [
    ("假設：中斷｜證據：app.log:L10、L12" + TAIL, ONE, []),
    ("- **假設 1：** 中斷｜**證據：** `app.log:L10`" + TAIL, ONE, []),
    ("假設：中斷｜證據：L3 核心.log:L5、app.log:L10" + TAIL, TWO, []),
    ("證據不足：需要 07:50 之前的 log", ONE, []),
    ("假設：中斷｜證據：app.log:L99" + TAIL, ONE, ["假設 1 引用了證據包沒有的 app.log:L99"]),
    ("假設：中斷｜證據：L10" + TAIL, TWO, ["假設 1 的 L10 沒有寫明檔名"]),
    ("假設：中斷｜證據：L3 核心.log:L10" + TAIL, TWO, ["假設 1 引用了證據包沒有的 L3 核心.log:L10"]),
    ("假設：可能是網路", ONE, ["假設 1 沒有附行號", "假設 1 沒有附驗證指令"]),
    ("應該是網路問題", ONE, ["找不到「假設：」或「證據不足：」開頭的行"]),
])
def test_check_answer(answer, data, problems):
    assert evidence.check_answer(answer, data) == problems


def test_cli_analyze_then_check(tmp_path, capsys):
    log, out, answer = tmp_path / "app.log", tmp_path / "out", tmp_path / "answer.md"
    log.write_text(flood(13_000), encoding="utf-8")
    assert main(["analyze", str(log), "--out", str(out), "--year", "2026"]) == 0
    for path in out.iterdir():
        assert b"Demo0nly" not in path.read_bytes(), path.name
    events = json.loads((out / "events.json").read_text(encoding="utf-8"))["events"]
    assert any(e["first_ref"] == f"app.log:L{ROOT}" for e in events)
    check = ["check", str(answer), "--evidence", str(out / "evidence.json")]
    for line, code in ((ROOT, 0), (49_999, 1)):
        answer.write_text(f"假設：傳輸中斷｜證據：app.log:L{line}{TAIL}", encoding="utf-8")
        assert main(check) == code
    assert main(["check", str(tmp_path / "none.md"), "--evidence", str(out / "evidence.json")]) == 2


def test_report_shows_log_location(cfg):
    sources = {"<b>.log": "2026-01-05 08:00:00 ERROR [a] host=H1 bad\n2026-01-05 08:00:01 ERROR [a] host=H1 bad"}
    page = outputs.render_html(analyze_texts(sources, cfg, year=2026))
    assert "<code>&lt;b&gt;.log:L1</code> 至 <code>&lt;b&gt;.log:L2</code>" in page
