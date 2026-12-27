import pytest

from conftest import TZ
from lac.parsers import parse_line, parse_lines, redact


def p(line):
    return parse_line(line, 2026, TZ)


def test_network_device_line():
    r = p("2026-11-16T08:00:20+08:00 TPE-A03-RTR01 %LINK-3-UPDOWN: Interface Gi0/1, changed state to down")
    assert (r["host"], r["error_code"], r["base_level"], r["source_type"]) == (
        "TPE-A03-RTR01", "LINK-3-UPDOWN", "ERROR", "network")
    assert r["timestamp"] == "2026-11-16T08:00:20+08:00"


def test_network_severity_digit_maps_to_level():
    levels = [p(f"2026-11-16T08:00:00+08:00 H1 %FAC-{n}-X: m")["base_level"] for n in range(8)]
    assert levels == ["CRITICAL"] * 3 + ["ERROR", "WARNING", "INFO", "INFO", "INFO"]


def test_syslog_rfc3164_with_pri_and_bsd_time():
    r = p("<11>Nov 16 08:03:10 TPE-OSS-APP01 kernel: EXT4-fs error: No space left on device")
    assert r["base_level"] == "ERROR" and r["host"] == "TPE-OSS-APP01"
    assert r["timestamp"] == "2026-11-16T08:03:10+08:00"


def test_syslog_single_digit_day_and_no_pri_uses_keywords():
    r = p("Nov  6 08:03:10 web01 nginx[77]: upstream connection refused")
    assert r["timestamp"].startswith("2026-11-06T08:03:10") and r["base_level"] == "ERROR"


def test_app_text_line_extracts_host_and_code():
    r = p("2026-11-16 08:02:11,120 ERROR [alarm-api] host=TPE-OSS-APP01 code=DB-1001 database timeout after 30000 ms")
    assert (r["host"], r["error_code"], r["base_level"]) == ("TPE-OSS-APP01", "DB-1001", "ERROR")
    assert r["message"] == "database timeout after 30000 ms"


def test_app_json_line():
    r = p('{"timestamp": "2026-11-16T08:04:00Z", "level": "error", "host": "A1", "code": "KPI-2040", "message": "job failed"}')
    assert r["source_type"] == "app_json" and r["error_code"] == "KPI-2040"
    assert r["ts"] == 1794816240


def test_unparseable_lines_are_reported_not_dropped():
    recs, bad = parse_lines(["--- rotated ---", "", "Nov 16 broken", "2026-13-40T99:00:00 H %A-1-B: x"], 2026, TZ, "f")
    assert recs == [] and [b["line_number"] for b in bad] == [1, 3, 4]


def test_secrets_are_masked_in_message_and_raw():
    r = p("<86>Nov 16 08:02:00 db01 sudo: ops : COMMAND=/usr/bin/psql password=Example-Only-Value")
    assert "Example-Only-Value" not in r["message"] and "Example-Only-Value" not in r["raw"]
    assert "password=****" in r["message"]
    assert redact("Authorization: Bearer abcDEF123456.xyz") == "Authorization: Bearer ****"
    assert redact('api_key: "k-123" token=abc') == "api_key: **** token=****"
    # 未含機敏值的一般訊息不受影響
    assert redact("Failed password for invalid user admin") == "Failed password for invalid user admin"


@pytest.mark.parametrize("text", [
    "password='{} y'", "access_token: {}", '{{"api_key": "{}"}}', '{{"password":"a\\"{}"}}', "AWS_SECRET_ACCESS_KEY={}",
    "client_secret={}", "secret_key={}", "dbPassword={}", "postgres://u:{}@db/x", "redis://:{}@cache", "X-Api-Key: {}",
])
def test_secret_spellings_are_masked(text):
    masked = redact(text.format("Demo0nly"))
    assert "Demo0nly" not in masked and " y'" not in masked


@pytest.mark.parametrize("key", ["sk-" + "a1" * 12, "ghp_" + "a1" * 15, "AKIA" + "A1" * 8, "eyJhbGci.eyJzdWIi.c2ln"])
def test_known_key_formats_are_masked(key):
    assert redact(f"call failed {key} end") == "call failed **** end"


@pytest.mark.parametrize("text", [
    "Interface Gi0/1, changed state to down", "GET http://10.0.0.1:8080/a?b=1 user@example", "tokens used 5",
    "S1 setup failure cell 3", "risk-assessment-of-long-names",
])
def test_ordinary_messages_are_unchanged(text):
    assert redact(text) == text
