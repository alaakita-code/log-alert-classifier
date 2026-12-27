import csv
import json
import sqlite3

from lac import ADVISORY_NOTICE, store
from lac.cli import main
from lac.samples import write_samples


def run_cli(tmp_path):
    files = [str(p) for p in write_samples(tmp_path / "samples")]
    out = tmp_path / "out"
    assert main(["analyze", *files, "--out", str(out), "--year", "2026"]) == 0
    return out


def test_samples_are_deterministic(tmp_path):
    a = [p.read_text(encoding="utf-8") for p in write_samples(tmp_path / "a")]
    b = [p.read_text(encoding="utf-8") for p in write_samples(tmp_path / "b")]
    assert a == b


def test_cli_produces_all_outputs(tmp_path):
    out = run_cli(tmp_path)
    for name in ("events.csv", "events.json", "report.html", "lac.db",
                 "alarm_export_001.csv", "alarm_export_manifest.json", "evidence.md", "evidence.json"):
        assert (out / name).stat().st_size > 0, name

    data = json.loads((out / "events.json").read_text(encoding="utf-8"))
    stats = data["stats"]
    assert stats["parsed_lines"] + stats["unparsed_lines"] == stats["total_lines"]
    assert stats["unparsed_lines"] == 2 and len(data["unparsed"]) == 2
    assert sum(stats["lines_by_level"].values()) == stats["parsed_lines"]
    assert sum(e["count"] for e in data["events"]) == stats["parsed_lines"]
    assert [e["rank"] for e in data["events"]] == list(range(1, stats["event_count"] + 1))
    scores = [e["priority_score"] for e in data["events"]]
    assert scores == sorted(scores, reverse=True)

    top = data["events"][0]
    assert (top["host"], top["count"], top["priority"]) == ("TPE-A03-RTR01", 12, "P1")
    # 第 7 分鐘再次發生的鏈路中斷落在下一個時間窗，為獨立事件
    link = [e for e in data["events"] if e["host"] == "TPE-A03-RTR01" and e["error_code"] == "LINK-3-UPDOWN"]
    assert sorted(e["count"] for e in link) == [1, 12]

    with open(out / "events.csv", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == stats["event_count"] and rows[0]["event_id"] == top["event_id"]

    html = (out / "report.html").read_text(encoding="utf-8")
    assert ADVISORY_NOTICE in html and "width=device-width" in html
    assert html.count('<article class="event">') == stats["event_count"]


def test_no_secret_value_in_any_output(tmp_path):
    out = run_cli(tmp_path)
    for path in out.iterdir():
        blob = path.read_bytes()
        assert b"Example-Only-Value" not in blob and b"token=example-only" not in blob, path.name


def test_sqlite_round_trip_and_filters(tmp_path):
    out = run_cli(tmp_path)
    conn = store.connect(out / "lac.db")
    run_id = store.latest_run_id(conn)
    events = store.load_events(conn, run_id)
    stats = store.load_stats(conn, run_id)
    assert len(events) == stats["event_count"]
    assert all(e["priority"] == "P1" for e in store.load_events(conn, run_id, priority="P1"))
    assert len(store.load_events(conn, run_id, limit=3)) == 3
    assert conn.execute("SELECT COUNT(*) FROM logs WHERE run_id=?", (run_id,)).fetchone()[0] == stats["parsed_lines"]
    conn.close()
    assert isinstance(sqlite3.sqlite_version, str)


def test_missing_file_returns_error(tmp_path, capsys):
    assert main(["analyze", str(tmp_path / "none.log"), "--out", str(tmp_path / "o")]) == 2
    assert "找不到檔案" in capsys.readouterr().err
