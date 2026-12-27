"""站台失連查看：依失連時間列出前後的異常。內容均為模擬。"""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lac import outage
from lac.cli import main
from lac.samples import OUTAGES

LOG = """\
2026-12-25 08:00:00 ERROR [SITE001] old problem
2026-12-27 13:00:00 INFO [SITE001] periodic report ok
2026-12-27 14:00:00 WARNING [SITE001] air conditioner failure
2026-12-27 16:00:00 ERROR [SITE001] RRU-23 overheating
2026-12-27 16:05:00 ERROR [SITE001] RRU-23 overheating
2026-12-27 16:30:00 ERROR [SITE001] something unknown broke
2026-12-27 19:30:00 INFO [SITE001] unit restart completed
2026-12-27 19:40:00 ERROR [SITE001] RRU-23 overheating
"""
AT = "2026-12-27 17:00"


def view(cfg, text, at=AT, **kw):
    return outage.view({"pasted": text}, cfg, at, **kw)


def test_lists_problems_on_both_sides_in_time_order(cfg):
    rows = view(cfg, LOG)["rows"]
    assert [(r["time"][11:16], r["side"], r["marks"], r["count"]) for r in rows] == [
        ("14:00", "before", ["冷氣"], 1), ("16:00", "before", ["高溫"], 2), ("16:30", "before", [], 1),
        ("19:30", "after", ["重啟"], 1), ("19:40", "after", ["高溫"], 1)]
    assert rows[1]["last_time"][11:16] == "16:05" and rows[1]["ref"] == "L4"


def test_repeats_are_not_joined_across_the_outage(cfg):
    text = "2026-12-27 16:59:00 ERROR [S] fan failure\n2026-12-27 17:01:00 ERROR [S] fan failure\n"
    assert [(r["side"], r["count"]) for r in view(cfg, text)["rows"]] == [("before", 1), ("after", 1)]


def test_unsorted_paste_is_ordered_and_other_devices_stay_separate(cfg):
    text = "\n".join(f"2026-12-27 {t} ERROR [S] RRU-{n} high temperature" for t, n in
                     (("16:02:00", 24), ("16:00:00", 23), ("16:01:00", 24)))
    assert [(r["time"][11:16], r["count"]) for r in view(cfg, text)["rows"]] == [("16:00", 1), ("16:01", 2)]


def test_window_can_be_changed(cfg):
    assert [r["time"][11:16] for r in view(cfg, LOG, hours=1)["rows"]] == ["16:00", "16:30"]
    assert view(cfg, LOG, hours=72)["rows"][0]["message"] == "old problem"


@pytest.mark.parametrize("message, marks", [
    ("機房高溫 48 度", ["高溫"]), ("over-temperature alarm", ["高溫"]), ("Temperature too high", ["高溫"]),
    ("冷氣故障", ["冷氣"]), ("HVAC fault", ["冷氣"]), ("風扇轉速異常", ["風扇"]), ("FanFailure in cabinet", ["風扇"]),
    ("市電中斷", ["斷電"]), ("mains power failure", ["斷電"]), ("battery voltage low 44.1V", ["電池"]), ("running on battery", ["電池"]), ("battery recharged", ["電池"]),
    ("設備重新啟動", ["重啟"]), ("high temperature caused by fan failure", ["高溫", "風扇"]),
    ("mains power restored", ["斷電解除"]), ("高溫告警解除", ["高溫解除"]),
    ("output power reduced", []), ("fanout queue slow", []), ("clock sync lost", []), ("temperature sensor missing", []),
])
def test_marks(cfg, message, marks):
    assert view(cfg, f"2026-12-27 16:00:00 ERROR [S] {message}")["rows"][0]["marks"] == marks


def test_alarm_listing_time_zone_is_converted(cfg):
    text = ("Date & Time (UTC) S Specific Problem                    MO (Cause/AdditionalInfo)\n"
            "2026-12-27 08:00:00 M Overheating                        FieldReplaceableUnit=RRU-23 (x)")
    row = view(cfg, text)["rows"][0]
    assert (row["time"][11:16], row["side"], row["marks"]) == ("16:00", "before", ["高溫"])


def test_missing_year_follows_the_outage(cfg):
    assert view(cfg, "Dec 27 16:00:00 S app: fan failure", at="2025-12-27 17:00")["rows"][0]["time"].startswith("2025-12-27")


def test_text_states_what_is_missing(cfg):
    assert "這段時間沒有 Log" in outage.to_text(view(cfg, "2026-12-01 00:00:00 ERROR [S] fan failure"))
    assert "沒有列出異常" in outage.to_text(view(cfg, "2026-12-27 16:00:00 INFO [S] periodic report ok"))
    assert "1 行看不懂時間或格式" in outage.to_text(view(cfg, LOG + "no time here"))


def test_text_puts_the_outage_between_both_sides(cfg):
    lines = outage.to_text(view(cfg, LOG)).splitlines()
    cut = next(i for i, line in enumerate(lines) if "失連" in line and "──" in line)
    assert "something unknown" in lines[cut - 1] and "restart" in lines[cut + 1]


def test_secrets_are_masked(cfg):
    assert "hunter2" not in outage.to_text(view(cfg, "2026-12-27 16:00:00 ERROR [S] login failed password=hunter2"))


def test_bad_time_is_rejected(cfg):
    with pytest.raises(ValueError):
        view(cfg, LOG, at="昨天下午")


def test_cli_reads_same_named_files(tmp_path, capsys):
    for day, text in (("a", "air conditioner failure"), ("b", "fan failure")):
        (tmp_path / day).mkdir()
        (tmp_path / day / "S.log").write_text(f"2026-12-27 16:00:00 ERROR [S] {text}\n", encoding="utf-8")
    assert main(["outage", str(tmp_path / "a/S.log"), str(tmp_path / "b/S.log"), "--at", AT]) == 0
    out = capsys.readouterr().out
    assert "air conditioner failure" in out and "fan failure" in out
    assert main(["outage", str(tmp_path / "a/S.log"), "--at", "x"]) == 2
    assert main(["outage", str(tmp_path / "none.log"), "--at", AT]) == 2


def test_dashboard_page_accepts_paste():
    app = AppTest.from_file(str(Path(__file__).parents[1] / "dashboard.py"), default_timeout=60).run()
    app.radio[0].set_value("站台失連").run()
    assert "（風扇）" in app.code[0].value                      # 預設顯示模擬案例
    app.selectbox[0].set_value("自行貼上").run()
    assert not app.code and app.text_area[0].value == ""        # 自行貼上時不混入模擬內容
    app.text_area[0].set_value(LOG)
    app.text_input[0].set_value("2026/12/27 17:00").run()
    assert not app.exception and "── 失連 ──" in app.code[0].value and "（冷氣）" in app.code[0].value
    app.text_input[0].set_value("下午五點").run()
    assert not app.exception and "YYYY-MM-DD HH:MM" in app.error[0].value


@pytest.mark.parametrize("name, before, after", [
    ("機櫃風扇故障後設備過熱", ["風扇", "高溫", "高溫", "重啟"], ["重啟", "高溫"]),
    ("冷氣故障後設備過熱", ["冷氣", "高溫", "高溫", "重啟"], ["冷氣解除", "高溫解除", "重啟"]),
    ("停電後電池耗盡", ["斷電、電池", "高溫", "電池"], ["斷電解除", "重啟", "高溫解除"]),
])
def test_simulated_cases(cfg, name, before, after):
    at, text = OUTAGES[name]
    data = view(cfg, text, at=at)
    assert [["、".join(r["marks"]) for r in data["rows"] if r["side"] == side] for side in ("before", "after")] == [before, after]
    assert data["unread"] == data["outside"] == 0
