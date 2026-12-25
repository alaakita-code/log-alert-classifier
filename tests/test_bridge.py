import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from lac import bridge
from lac.samples import FILES
from lac.service import analyze_texts

NODE_SCRIPT = r"""
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
const repo = process.argv[2];
const { csvTextToObjects } = await import(repo + '/workers/lib/csv_parse.js');
const { normalizeAlarmBatch } = await import(repo + '/workers/lib/normalize.js');
const engine = createRequire(import.meta.url)(repo + '/rules/rca_engine.js');
const rows = csvTextToObjects(readFileSync(process.argv[3], 'utf8'));
const result = normalizeAlarmBatch(rows);
const alarms = result.normalized.map((a, i) => ({ id: 'a' + i, site_id: a.site_id, text: a.raw_text, severity: a.severity, ts: a.ts }));
const rules = result.normalized.map((a) => { const r = engine.matchRule(a.raw_text); return r ? r.id : null; });
console.log(JSON.stringify({ rows: rows.length, normalized: result.normalized, errors: result.errors,
  rules: rules, incidents: engine.correlateAlarms(alarms) }));
"""


def sample_events(cfg):
    return analyze_texts({name: build() for name, build in FILES.items()}, cfg, year=2026)["events"]


def test_rows_follow_platform_contract(cfg):
    rows, skipped = bridge.build_rows(sample_events(cfg), cfg)
    assert rows and skipped > 0
    assert all(list(r) == bridge.CSV_HEADER for r in rows)
    assert {r["severity"] for r in rows} <= {"critical", "major", "minor", "warning"}
    assert [r["timestamp"] for r in rows] == sorted(r["timestamp"] for r in rows)
    keys = [(r["site_id"], r["description"], r["timestamp"]) for r in rows]
    assert len(keys) == len(set(keys)), "平台以這三欄判定重複，匯出列不可互相重複"


def test_export_is_stable_across_runs(cfg):
    assert bridge.build_rows(sample_events(cfg), cfg) == bridge.build_rows(sample_events(cfg), cfg)


def test_files_split_at_platform_batch_limit(cfg, tmp_path):
    base = sample_events(cfg)[0]
    events = [dict(base, event_id=f"E{i}", first_ts=i, first_seen=f"2026-11-16T08:00:00+08:00", host=f"H{i}")
              for i in range(5001)]
    manifest = bridge.write_files(events, cfg, tmp_path)
    assert [f["rows"] for f in manifest["files"]] == [5000, 1]
    first = (tmp_path / "alarm_export_001.csv").read_text(encoding="utf-8").splitlines()
    assert first[0] == "site_id,description,severity,timestamp" and len(first) == 5001


def test_nothing_to_export_writes_manifest_only(cfg, tmp_path):
    manifest = bridge.write_files([], cfg, tmp_path)
    assert manifest["exported_rows"] == 0 and manifest["files"] == []
    assert not list(tmp_path.glob("alarm_export_*.csv"))


def test_push_sends_multipart_file_field(tmp_path):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["type"] = self.headers["Content-Type"]
            seen["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            payload = json.dumps({"ok": True, "imported": 1}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    path = tmp_path / "alarm_export_001.csv"
    path.write_text("site_id,description,severity,timestamp\nS1,x,major,2026-11-16T08:00:00+08:00\n", encoding="utf-8")
    response = bridge.push_file(f"http://127.0.0.1:{server.server_port}/api/alarms/import", path)
    server.server_close()
    assert response == {"ok": True, "imported": 1} and seen["path"] == "/api/alarms/import"
    assert seen["type"].startswith("multipart/form-data; boundary=")
    assert b'name="file"; filename="alarm_export_001.csv"' in seen["body"] and b"S1,x,major" in seen["body"]


def test_platform_accepts_export(cfg, tmp_path, platform_repo):
    """以平台 repo 的 CSV 解析、正規化與根因規則引擎實際處理匯出檔。"""
    events = sample_events(cfg)
    bridge.write_files(events, cfg, tmp_path)
    script = tmp_path / "contract.mjs"
    script.write_text(NODE_SCRIPT, encoding="utf-8")
    proc = subprocess.run(["node", str(script), str(platform_repo.resolve()), str(tmp_path / "alarm_export_001.csv")],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    expected, _ = bridge.build_rows(events, cfg)

    assert got["errors"] == [] and got["rows"] == len(expected) == len(got["normalized"])
    for sent, parsed in zip(expected, got["normalized"]):
        assert parsed["site_id"] == sent["site_id"] and parsed["raw_text"] == sent["description"]
        assert parsed["severity"] == sent["severity"]
    exported = [e for e in sorted(events, key=lambda e: (e["first_ts"], e["event_id"]))
                if e["level"] != "INFO"]
    assert [a["ts"] for a in got["normalized"]] == [e["first_ts"] for e in exported]

    hit = dict(zip([r["description"].split(" | ")[0] for r in expected], got["rules"]))
    assert hit["Transmission Link Down"] == "R-TX-001"
    assert hit["Power Supply Failure"] == "R-PWR-001"
    assert hit["Hardware Module Fault"] == "R-HW-001"
    assert hit["Cell Offline"] == "R-CELL-001"

    # 平台以站點＋15 分鐘時間窗關聯：TPE-A03 的傳輸、小區、登入失敗事件併為一筆，根因為傳輸
    incidents = {}
    for item in got["incidents"]:
        incidents.setdefault(item["site_id"], []).append(item)
    assert len(incidents["TPE-A03"]) == 1 and len(incidents["TPE-A03"][0]["alarm_ids"]) == 5
    assert incidents["TPE-A03"][0]["root_cause_rule_id"] == "R-TX-001"
    assert incidents["TPE-B07"][0]["root_cause_rule_id"] == "R-PWR-001"
    assert incidents["TPE-C01"][0]["root_cause_rule_id"] == "R-HW-001"
