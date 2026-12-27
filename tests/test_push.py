"""送出至平台：Token、重新導向、錯誤回報，以及對平台實際程式的端對端測試。"""
import json
import os
import subprocess
import threading
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lac import bridge
from lac.cli import main
from lac.samples import write_samples

TOKEN = "unit-test-only-token"
OK = {"ok": True, "imported": 1, "skipped": 0, "errors": []}


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv(bridge.TOKEN_ENV, TOKEN)


@pytest.fixture
def export(tmp_path):
    path = tmp_path / "alarm_export_001.csv"
    path.write_text("site_id,description,severity,timestamp\nS1,x,major,2026-11-16T08:00:00+08:00\n", encoding="utf-8")
    return path


@contextmanager
def serve(status=200, body=OK, headers=None):
    """固定回應的本機伺服器；seen 記錄收到的請求。"""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self):
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append({"method": self.command, "path": self.path, "headers": self.headers, "body": data})
            payload = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(status)
            for key, value in {"Content-Length": str(len(payload)), **(headers or {})}.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = handle_any

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/api/alarms/import", seen
    finally:
        server.shutdown()
        server.server_close()


def test_push_sends_token_and_multipart_file_field(export):
    with serve() as (url, seen):
        result = bridge.push_file(url, export)
    assert (result["sent"], result["imported"], result["duplicates"], result["rejected"]) == (1, 1, 0, 0)
    request = seen[0]
    assert request["path"] == "/api/alarms/import" and request["headers"][bridge.TOKEN_HEADER] == TOKEN
    assert request["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'name="file"; filename="alarm_export_001.csv"' in request["body"] and b"S1,x,major" in request["body"]


@pytest.mark.parametrize("value", ["", "  ", "secret\nvalue", "secret 密碼"])
def test_unusable_token_stops_before_sending(export, monkeypatch, value):
    monkeypatch.setenv(bridge.TOKEN_ENV, value)
    with serve() as (url, seen):
        with pytest.raises(bridge.PushError) as caught:
            bridge.push_file(url, export)
    assert not seen and bridge.TOKEN_ENV in str(caught.value) and "secret" not in str(caught.value)


@pytest.mark.parametrize("url", ["http://platform.example/api/alarms/import", "http://localhost.example/x",
                                 "ftp://127.0.0.1/x", "platform.example/x", "http://[", ""])
def test_token_is_never_sent_without_https(export, url):
    with pytest.raises(bridge.PushError, match="https"):
        bridge.push_file(url, export)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_is_not_followed(export, status):
    with serve() as (other, received), serve(status, b"", {"Location": other}) as (url, _):
        with pytest.raises(bridge.PushError, match="重新導向"):
            bridge.push_file(url, export)
    assert received == []


@pytest.mark.parametrize("status, body, expected", [
    (401, {"ok": False, "error": "未授權", "code": "UNAUTHORIZED"}, "401"),
    (503, {"ok": False, "error": "寫入功能目前停用中", "code": "WRITE_DISABLED"}, "WRITE_DISABLED"),
    (500, {"ok": False, "error": f"echo {TOKEN}"}, "HTTP 500"),
    (404, b"<html>not found</html>", "404"),
    (200, b"<!doctype html><title>dashboard</title>", "/api/alarms/import"),
    (200, {"imported": 1, "skipped": 0}, "/api/alarms/import"),
    (200, {"ok": True, "imported": 0, "skipped": 0}, "筆數不符"),
])
def test_failures_are_reported_without_token(export, capsys, status, body, expected):
    with serve(status, body) as (url, _):
        assert main(["push", "--url", url, "--file", str(export)]) == 1
    captured = capsys.readouterr()
    assert expected in captured.err and TOKEN not in captured.err + captured.out


def test_short_token_does_not_corrupt_the_reply(export, monkeypatch):
    monkeypatch.setenv(bridge.TOKEN_ENV, "t")
    with serve(200, {**OK, "warnings": ["note t"]}) as (url, _):
        result = bridge.push_file(url, export)
    assert result["imported"] == 1 and "t" not in result["warnings"][0]


def test_connection_failure_is_reported(export, capsys):
    with serve() as (url, _):
        pass
    assert main(["push", "--url", url, "--file", str(export)]) == 1
    assert "連線失敗" in capsys.readouterr().err


def test_rows_rejected_by_platform_fail_the_command(export, capsys):
    body = {"ok": True, "imported": 0, "skipped": 1, "errors": [{"row_index": 0, "error": f"缺少 site_id {TOKEN}"}]}
    with serve(200, body) as (url, _):
        assert main(["push", "--url", url, "--file", str(export)]) == 1
    captured = capsys.readouterr()
    assert "格式不符 1" in captured.out and "缺少 site_id" in captured.err and TOKEN not in captured.err


@pytest.fixture
def platform(platform_repo):
    """平台 repo 的實際 Worker 程式，執行於本機。"""
    script = Path(__file__).with_name("platform_server.mjs")
    proc = subprocess.Popen(["node", str(script), str(platform_repo.resolve())], stdout=subprocess.PIPE,
                            text=True, encoding="utf-8", env={**os.environ, "INGEST_TOKEN": TOKEN})
    try:
        port = proc.stdout.readline().strip()
        assert port, "模擬後端未啟動"
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        proc.stdout.close()


def query(base, path):
    request = urllib.request.Request(base + path, headers={bridge.TOKEN_HEADER: TOKEN})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as response:
        return json.loads(response.read())


def test_log_to_platform_incidents_end_to_end(platform, tmp_path, monkeypatch, capsys):
    """log → 分析 → 匯出 → 帶 Token 送出 → 平台歸類；重送不新增，Token 錯誤不寫入。"""
    out = tmp_path / "out"
    files = [str(p) for p in write_samples(tmp_path / "samples")]
    assert main(["analyze", *files, "--out", str(out), "--year", "2026"]) == 0
    exported = json.loads((out / "alarm_export_manifest.json").read_text(encoding="utf-8"))["exported_rows"]
    push = ["push", "--url", platform + "/api/alarms/import", "--file", str(out / "alarm_export_001.csv")]

    monkeypatch.setenv(bridge.TOKEN_ENV, "wrong-token-value")
    capsys.readouterr()
    assert main(push) == 1
    refused = capsys.readouterr()
    assert "401" in refused.err and "wrong-token-value" not in refused.err + refused.out
    assert query(platform, "/api/alarms?limit=500")["alarms"] == []

    monkeypatch.setenv(bridge.TOKEN_ENV, TOKEN)
    assert main(push) == 0
    assert f"送出 {exported} 筆：匯入 {exported}，重複略過 0，格式不符 0" in capsys.readouterr().out
    assert main(push) == 0
    assert f"送出 {exported} 筆：匯入 0，重複略過 {exported}，格式不符 0" in capsys.readouterr().out

    alarms = query(platform, "/api/alarms?limit=500")["alarms"]
    assert len(alarms) == exported and all(alarm["incident_id"] for alarm in alarms)
    incidents = [i for i in query(platform, "/api/incidents")["incidents"] if i["site_id"] == "TPE-A03"]
    assert [(i["alarm_count"], i["root_cause_rule_id"]) for i in incidents] == [(5, "R-TX-001")]


@pytest.mark.parametrize("message", ["Cell {} offline", "RRU-{} hardware fault", "SectorCarrier={} hardware fault"])
def test_two_parts_reach_platform_as_separate_alarms(platform, tmp_path, monkeypatch, capsys, message):
    """同一設備、同一秒的兩個小區、無線單元或載波告警，平台須各自收下，不可視為重複。"""
    log, out = tmp_path / "ran.log", tmp_path / "out"
    line = "2026-01-05 08:00:00 ERROR [ran] host=TPE-A03-GNB01 " + message + "\n"
    log.write_text(line.format(1) + line.format(2) + line.format(1), encoding="utf-8")
    assert main(["analyze", str(log), "--out", str(out)]) == 0
    monkeypatch.setenv(bridge.TOKEN_ENV, TOKEN)
    assert main(["push", "--url", platform + "/api/alarms/import", "--file", str(out / "alarm_export_001.csv")]) == 0
    assert "送出 2 筆：匯入 2，重複略過 0，格式不符 0" in capsys.readouterr().out
    assert len(query(platform, "/api/alarms?limit=500")["alarms"]) == 2
    incidents = query(platform, "/api/incidents")["incidents"]
    assert [(i["site_id"], i["alarm_count"]) for i in incidents] == [("TPE-A03", 2)]
