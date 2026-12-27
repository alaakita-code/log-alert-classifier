"""設備告警列表文字檔；設備與小區名稱均為虛構。"""
import json
from datetime import timedelta, timezone

import pytest

from lac.cli import main
from lac.parsers import parse_lines
from lac.service import analyze_texts

HEADER = "Date & Time ({}) S Specific Problem                    MO (Cause/AdditionalInfo)"
FRAME = "=" * 100


def listing(*rows, node="GNB01", zone="Local"):
    return [f"{node}> list", "", "Starting to retrieve active alarms", f"Nr of active alarms are: {len(rows)}",
            FRAME, HEADER.format(zone), FRAME, *rows, f">>> Total: {len(rows)} Alarms (0 Critical, {len(rows)} Major)"]


ROWS = (
    "2015-11-03 11:14:16 M Service Unavailable                 EUtranCellFDD=CELLA_6 (InconsistentConfiguration)",
    "2015-11-03 11:14:16 M Service Unavailable                 EUtranCellFDD=CELLA_5 (InconsistentConfiguration)",
    "2015-11-03 11:14:20 m Service Degraded                    EUtranCellFDD=CELLB",
    "2015-11-03 11:14:21 M HW Fault                            Equipment=1,FieldReplaceableUnit=RRU-23 (PC:ExternalPowerSupplyFailure)",
    "2015-11-03 11:14:21 M HW Fault                            Equipment=1,FieldReplaceableUnit=RRU-24 (PC:ExternalPowerSupplyFailure)",
    "2015-11-03 11:43:14 C Line Card Missing                   Slot=17",
    "2015-11-03 11:43:14 C Line Card Missing                   Slot=18",
)


def run(cfg, rows, name="dump.log"):
    return analyze_texts({name: "\n".join(rows)}, cfg)


def test_listing_becomes_one_event_per_object(cfg):
    result = run(cfg, listing(*ROWS))
    assert result["unparsed"] == [] and result["stats"]["parsed_lines"] == len(ROWS)
    got = sorted((e["host"], e["error_code"], e["cell_id"], e["unit_id"], e["count"]) for e in result["events"])
    assert got == sorted([
        ("GNB01", "Service Unavailable", "CELLA_6", "", 1), ("GNB01", "Service Unavailable", "CELLA_5", "", 1),
        ("GNB01", "Service Degraded", "CELLB", "", 1), ("GNB01", "HW Fault", "", "RRU-23", 1),
        ("GNB01", "HW Fault", "", "RRU-24", 1), ("GNB01", "Line Card Missing", "", "SLOT=17", 1),
        ("GNB01", "Line Card Missing", "", "SLOT=18", 1)])


@pytest.mark.parametrize("mark,level", [("C", "CRITICAL"), ("M", "ERROR"), ("m", "WARNING"), ("w", "WARNING")])
def test_severity_is_case_sensitive(cfg, mark, level):
    records = run(cfg, [f"2015-11-03 11:14:16 {mark} Some Problem Slot=1"])["records"]
    assert [r["base_level"] for r in records] == [level]


@pytest.mark.parametrize("zone,seen", [("Local", "2015-11-03T11:14:16+08:00"), ("UTC", "2015-11-03T19:14:16+08:00")])
def test_header_decides_time_zone(cfg, zone, seen):
    assert run(cfg, listing(ROWS[0], zone=zone))["events"][0]["first_seen"] == seen


def test_time_zone_does_not_leak_into_next_listing(cfg):
    events = run(cfg, listing(ROWS[0], zone="UTC") + listing(ROWS[2], node="GNB02"))["events"]
    assert {e["host"]: e["first_seen"][11:16] for e in events} == {"GNB01": "19:14", "GNB02": "11:14"}


def test_node_name_sources(cfg):
    connected = "Connected to 192.0.2.9 (SubNetwork=A,MeContext=GNB_X,ManagedElement=1)"
    assert run(cfg, [connected, ROWS[0]])["events"][0]["host"] == "GNB_X"
    assert run(cfg, ["Connected to 192.0.2.9 (SubNetwork=A,ManagedElement=GNB_Y)", ROWS[0]])["events"][0]["host"] == "GNB_Y"
    assert run(cfg, ["GNB_Z> get 0", ROWS[0]])["events"][0]["host"] == "GNB_Z"
    assert run(cfg, ["Connected to 192.0.2.9 (ManagedElement=1)", ROWS[0]], "TPE 01.log")["events"][0]["host"] == "TPE-01"
    # 檔名格式：日期-時間_設備.log
    assert run(cfg, [ROWS[0]], "261228-060000_GNB01.log")["events"][0]["host"] == "GNB01"
    # 同一檔案接續另一台設備時，不可沿用前一台的名稱
    assert {e["host"] for e in run(cfg, [connected, ROWS[0], "GNB_Z> list", ROWS[1]])["events"]} == {"GNB_X", "GNB_Z"}


def test_repeated_listing_does_not_inflate_count(cfg):
    events = run(cfg, listing(*ROWS) * 3)["events"]
    assert len(events) == len(ROWS) and {e["count"] for e in events} == {1}


def test_other_content_is_still_reported_as_unparsed(cfg):
    odd = ["2015-11-03 11:14:16 AL M Service Unavailable EUtranCellFDD=A1", "2015-13-03 11:14:16 M Bad Date Slot=1",
           "GNB01> st cell", "Last MO: 1838.", "2015-11-03 11:14:16 X Unknown Slot=1"]
    assert [u["raw"] for u in run(cfg, odd)["unparsed"]] == odd


def test_cli_masks_and_exports(tmp_path):
    log, out = tmp_path / "GNB07.log", tmp_path / "out"
    log.write_text("\n".join([*ROWS, "2015-11-03 12:00:00 M Login Problem Slot=3 (password=Demo0nly)"]), encoding="utf-8")
    assert main(["analyze", str(log), "--out", str(out)]) == 0
    assert all(b"Demo0nly" not in p.read_bytes() for p in out.iterdir())
    events = json.loads((out / "events.json").read_text(encoding="utf-8"))["events"]
    assert {e["host"] for e in events} == {"GNB07"}
    rows = (out / "alarm_export_001.csv").read_text(encoding="utf-8").splitlines()[1:]
    assert len(rows) == len(set(rows)) == len(ROWS) + 1


def test_terminal_colour_codes_do_not_hide_alarms():
    lines = ["\x1b[1mGNB01>\x1b[0m alt",
             "Date & Time (UTC) S Specific Problem                    MO (Cause/AdditionalInfo)",
             "\x1b[31m2024-03-11 13:23:57 C Service Unavailable                NRCellDU=NR01_1 (x)\x1b[0m\r\n",
             "\x1b[1;33m2024-03-11T13:24:00Z\x1b[K other text\x1b[0m"]
    records, unparsed = parse_lines(lines, 2024, timezone(timedelta(hours=8)), "x.log")
    alarms = [r for r in records if r["source_type"] == "alarm_listing"]
    assert [(r["host"], r["error_code"], r["line_number"]) for r in alarms] == [("GNB01", "Service Unavailable", 3)]
    assert "\x1b" not in str(records) + str(unparsed)
    assert "[31m" not in str(records) and "[K" not in str(unparsed) + str(records)
