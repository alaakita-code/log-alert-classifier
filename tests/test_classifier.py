"""以本機 HTTP 伺服器模擬 LLM API，驗證請求、重試、回應檢查與錯誤隔離。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lac import classifier, cli, evaluate
from lac.samples import FILES
from lac.service import analyze_texts

FAKE_KEY = "unit-test-value"
LABELS = "data/eval/labels.csv"
TELECOM_LABELS = "data/eval/labels_telecom.csv"


@pytest.fixture
def fake_api(monkeypatch):
    """responder(items, 次數) 回傳（HTTP 狀態, 回覆列）；回覆為 str 時原樣送出。"""
    monkeypatch.setenv(classifier.KEY_ENV, FAKE_KEY)
    state = {"requests": [], "responder": lambda items, n: (200, [
        {"id": i["id"], "category": "database", "reason": "測試"} for i in items])}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append({"path": self.path, "headers": dict(self.headers), "body": body})
            prompt = body["contents"][0]["parts"][0]["text"]
            items = json.loads(prompt.split("log（JSON）：\n", 1)[1])
            status, rows = state["responder"](items, len(state["requests"]))
            text = rows if isinstance(rows, str) else json.dumps(rows, ensure_ascii=False)
            payload = {"candidates": [{"content": {"parts": [{"text": text}]}}]} if status == 200 else {"error": text}
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}/v1beta"
    yield state
    server.shutdown()
    server.server_close()


def analysed(cfg):
    return analyze_texts({name: build() for name, build in FILES.items()}, cfg, year=2026)["events"]


def items(count, message="odd message"):
    return [{"id": f"X{i}", "error_code": "", "message": message} for i in range(count)]


def test_only_unmatched_warning_or_above_is_sent(cfg, fake_api):
    events = analysed(cfg)
    result = classifier.apply(events, cfg, base_url=fake_api["url"], wait=0)
    expected = [e for e in events if not e["rule_id"] and e["level"] != "INFO"]
    assert expected and result == {"sent": len(expected), "done": len(expected), "errors": []}
    assert {e["event_id"] for e in events if e["llm_category"]} == {e["event_id"] for e in expected}


def test_suggestion_never_changes_rule_results(cfg, fake_api):
    before, after = analysed(cfg), analysed(cfg)
    classifier.apply(after, cfg, base_url=fake_api["url"], wait=0)
    keys = ("event_id", "rank", "category", "level", "priority", "priority_score")
    assert [[e[k] for k in keys] for e in before] == [[e[k] for k in keys] for e in after]


def test_key_in_header_only_and_payload_is_sanitized(cfg, fake_api):
    classifier.classify_items(items(1, "login 10.1.2.3 aa:bb:cc:dd:ee:ff password=Example-Only"), cfg,
                              base_url=fake_api["url"], wait=0)
    request = fake_api["requests"][0]
    assert {k.lower(): v for k, v in request["headers"].items()}["x-goog-api-key"] == FAKE_KEY
    body = json.dumps(request["body"], ensure_ascii=False)
    assert FAKE_KEY not in request["path"] + body
    assert not any(value in body for value in ("10.1.2.3", "aa:bb:cc", "Example-Only"))


def test_items_are_sent_in_batches(cfg, fake_api):
    found, errors = classifier.classify_items(items(23), cfg, base_url=fake_api["url"], wait=0)
    assert len(found) == 23 and not errors and len(fake_api["requests"]) == 3


def test_retry_then_success(cfg, fake_api):
    ok = fake_api["responder"]
    fake_api["responder"] = lambda rows, n: (429, "busy") if n < 3 else ok(rows, n)
    found, errors = classifier.classify_items(items(1), cfg, base_url=fake_api["url"], wait=0)
    assert len(found) == 1 and not errors and len(fake_api["requests"]) == 3


@pytest.mark.parametrize("status,calls", [(429, 3), (503, 3), (400, 1), (403, 1)])
def test_failure_is_reported_without_key(cfg, fake_api, status, calls):
    fake_api["responder"] = lambda rows, n: (status, f"rejected {FAKE_KEY}")
    found, errors = classifier.classify_items(items(1), cfg, base_url=fake_api["url"], wait=0)
    assert not found and len(fake_api["requests"]) == calls
    assert str(status) in errors[0] and FAKE_KEY not in errors[0]


def test_one_failed_batch_does_not_discard_others(cfg, fake_api):
    ok = fake_api["responder"]
    fake_api["responder"] = lambda rows, n: (400, "bad") if n == 1 else ok(rows, n)
    found, errors = classifier.classify_items(items(15), cfg, base_url=fake_api["url"], wait=0)
    assert len(found) == 5 and len(errors) == 1


def test_invalid_rows_are_dropped():
    good = {"id": "A", "category": "power", "reason": "r"}
    rows = [good, {"id": "Z", "category": "power", "reason": ""}, {"id": "B", "category": "P1", "reason": ""},
            {"id": "C", "category": "power"}, {"id": "C", "category": "other"}, "text"]
    assert classifier.parse_reply(json.dumps(rows), {"A", "B", "C"}, ["power", "other"]) == {
        "A": {"category": "power", "reason": "r"}}


@pytest.mark.parametrize("text", ["not json", "{}"])
def test_malformed_reply_is_an_error(cfg, fake_api, text):
    fake_api["responder"] = lambda rows, n: (200, text)
    found, errors = classifier.classify_items(items(1), cfg, base_url=fake_api["url"], wait=0)
    assert not found and len(errors) == 1


def test_cli_without_key_still_writes_all_outputs(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(classifier.KEY_ENV, raising=False)
    log = tmp_path / "app.log"
    log.write_text(FILES["app.log"](), encoding="utf-8")
    assert cli.main(["analyze", str(log), "--out", str(tmp_path / "out"), "--llm-model"]) == 0
    assert classifier.KEY_ENV in capsys.readouterr().err
    assert (tmp_path / "out" / "report.html").is_file()


def test_cli_writes_suggestion_to_outputs(tmp_path, fake_api):
    log = tmp_path / "app.log"
    log.write_text(FILES["app.log"](), encoding="utf-8")
    out = tmp_path / "out"
    assert cli.main(["analyze", str(log), "--out", str(out), "--llm-model", "--llm-url", fake_api["url"]]) == 0
    assert "LLM 類別建議" in (out / "report.html").read_text(encoding="utf-8")
    for path in out.iterdir():
        assert FAKE_KEY.encode() not in path.read_bytes(), path.name


def test_every_category_has_description(cfg):
    assert set(classifier.categories(cfg)) == set(classifier.DESCRIPTIONS)


def test_label_files_are_valid_and_cover_every_category(cfg):
    general, telecom = evaluate.load_labels(LABELS, cfg), evaluate.load_labels(TELECOM_LABELS, cfg)
    assert {r["expected_category"] for r in general + telecom} == set(classifier.categories(cfg))
    assert not {r["id"] for r in general} & {r["id"] for r in telecom}
    assert all(r["reviewed_by"] for r in telecom)


def test_5g_and_4g_label_files_are_paired_and_sourced(cfg):
    """前六筆為相同狀況的 5G 與 4G 訊息，標註必須一致；每筆都要有程式碼出處。"""
    nr, lte = (evaluate.load_labels(f"data/eval/labels_{name}.csv", cfg) for name in ("5g", "4g"))
    assert len(nr) == len(lte) == 7
    assert [evaluate.accepted(r) for r in nr[:6]] == [evaluate.accepted(r) for r in lte[:6]]
    assert all("src/" in r["label_note"] or "srsenb/" in r["label_note"] for r in nr + lte)


def test_score_counts_missing_answer_as_wrong():
    rows = [{"id": str(i), "message": "m", "expected_category": c, "ambiguous": ""}
            for i, c in enumerate(["power", "power", "cell", "other"])]
    result = evaluate.score(rows, {"0": "power", "1": "cell", "2": "cell"})
    assert (result["correct"], result["accuracy"], result["no_answer"]) == (2, 0.5, 1)
    assert result["by_category"]["power"] == {"support": 2, "recall": 0.5, "precision": 1.0}
    assert result["by_category"]["cell"] == {"support": 1, "recall": 1.0, "precision": 0.5}


def test_also_accept_counts_as_correct_but_not_strict():
    rows = [{"id": "A", "message": "m", "expected_category": "hardware", "also_accept": "environment|other",
             "ambiguous": "Y"}]
    result = evaluate.score(rows, {"A": "environment"})
    assert (result["accuracy"], result["strict_accuracy"], result["errors"]) == (1.0, 0.0, [])
    assert evaluate.score(rows, {"A": "power"})["accuracy"] == 0.0


def test_unknown_also_accept_is_rejected(tmp_path, cfg):
    path = tmp_path / "labels.csv"
    path.write_text(",".join(evaluate.COLUMNS) + "\nA,,m,power,typo,,,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="typo"):
        evaluate.load_labels(path, cfg)


def test_evaluate_hybrid_prefers_rule_when_matched(cfg, fake_api):
    rows = evaluate.load_labels(LABELS, cfg)
    report = evaluate.evaluate(rows, cfg, "fake", fake_api["url"], wait=0)
    rules = evaluate.predict_rules(rows, cfg)
    expected = sum(r["expected_category"] == (rules[r["id"]] if rules[r["id"]] != "other" else "database")
                   for r in rows)
    assert report["results"]["hybrid"]["correct"] == expected
    assert "暫定" in evaluate.to_markdown(report)
