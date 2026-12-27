"""原始 log 解析：syslog、應用程式 log（文字與 JSON）、網路設備 log、設備告警列表。

每一行解析為 dict：ts（epoch 秒）、timestamp（ISO 8601）、host、source_type、
base_level、error_code、message、raw。無法解析的行不丟棄，由 parse_lines 另外回傳。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from .alarm_listing import Session

_TS = (
    r"(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
    r"|[A-Z][a-z]{2} +\d{1,2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)"
)
_PRI = r"(?:<(?P<pri>\d{1,3})>(?:1 )?)?"

RE_NET = re.compile(
    r"^" + _PRI + _TS + r"\s+(?P<host>[\w.\-]+)\s+(?:\d+:\s+)?"
    r"%(?P<code>[A-Z0-9_]+-(?P<sev>[0-7])-[A-Z0-9_]+):\s*(?P<msg>.*)$"
)
RE_APP = re.compile(
    r"^" + _TS + r"\s+(?P<level>TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|CRITICAL|FATAL|ALERT|EMERG)"
    r"\s+\[(?P<app>[^\]]+)\]\s+(?P<msg>.*)$"
)
RE_SYSLOG = re.compile(
    r"^" + _PRI + _TS + r"\s+(?P<host>[\w.\-]+)\s+(?P<app>[\w./\-]+)(?:\[(?P<pid>\d+)\])?:\s*(?P<msg>.*)$"
)

RE_KV_HOST = re.compile(r"\bhost=([\w.\-]+)")
RE_KV_CODE = re.compile(r"\b(?:code|errno|error_code)=([\w.\-]+)")
RE_GENERIC_CODE = re.compile(r"\b([A-Z]{2,}[-_]\d{3,})\b")

# 機敏值遮蔽：password=、access_token=、client_secret=、"api_key": "…"、Authorization: Bearer、連線字串密碼、已知金鑰格式
RE_SECRET_KV = re.compile(
    r"(?i)((?:password|passwd|pwd|token|secret(?:[_-]?key)?|api[_-]?key|access[_-]?key|community)[\"']?)"
    r"(\s*[=:]\s*)(\"(?:\\.|[^\"\\])*\"|'[^']*'|\S+)"
)
RE_URL_PASSWORD = re.compile(r"(://[^\s:/@]*:)[^\s@/]+(?=@)")
RE_KNOWN_KEY = re.compile(
    r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{16}|AIza[\w-]{30,}"
    r"|eyJ[\w-]+\.[\w-]+\.[\w-]+)"
)
RE_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{6,}")
MASK = "****"

WORD_LEVEL = {
    "TRACE": "INFO", "DEBUG": "INFO", "INFO": "INFO", "NOTICE": "INFO",
    "WARN": "WARNING", "WARNING": "WARNING",
    "ERROR": "ERROR", "ERR": "ERROR",
    "CRITICAL": "CRITICAL", "FATAL": "CRITICAL", "ALERT": "CRITICAL", "EMERG": "CRITICAL",
}
RE_MSG_CRIT = re.compile(r"(?i)\b(critical|fatal|panic|emergency)\b")
RE_MSG_ERR = re.compile(r"(?i)\b(error|failed|failure|denied|refused)\b")
RE_MSG_WARN = re.compile(r"(?i)\b(warn|warning|degraded|retry|timeout)\b")


RE_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")  # 終端機的顏色與游標控制碼


def clean(text: str) -> str:
    """移除終端機控制碼，並換掉資料庫無法儲存的字元（NUL 與不成對的代理字元），避免單行損毀使整批寫入失敗。"""
    return RE_ANSI.sub("", text).replace("\x00", "\ufffd").encode("utf-8", "replace").decode("utf-8")


def redact(text: str) -> str:
    """遮蔽訊息中的密碼、token 與金鑰值。"""
    text = RE_SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    text = RE_URL_PASSWORD.sub(lambda m: m.group(1) + MASK, text)
    text = RE_KNOWN_KEY.sub(MASK, text)
    return RE_BEARER.sub(lambda m: m.group(1) + " " + MASK, text)


def syslog_severity_to_level(sev: int) -> str:
    """syslog 嚴重度 0–7 對應四級。"""
    if sev <= 2:
        return "CRITICAL"
    if sev == 3:
        return "ERROR"
    if sev == 4:
        return "WARNING"
    return "INFO"


def level_from_message(msg: str) -> str:
    if RE_MSG_CRIT.search(msg):
        return "CRITICAL"
    if RE_MSG_ERR.search(msg):
        return "ERROR"
    if RE_MSG_WARN.search(msg):
        return "WARNING"
    return "INFO"


def parse_offset(text: str) -> timezone:
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", text.strip())
    if not m:
        raise ValueError("時區格式需為 +08:00 形式：" + text)
    delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return timezone(delta if m.group(1) == "+" else -delta)


def parse_ts(text: str, year: int, tz: timezone) -> datetime | None:
    """ISO 8601 或 BSD syslog 時間（無年份時採用 year）轉為含時區的 datetime。"""
    text = text.strip()
    try:
        if text[:4].isdigit():
            iso = text.replace(",", ".").replace(" ", "T", 1)
            if iso.endswith("Z"):
                iso = iso[:-1] + "+00:00"
            m = re.search(r"([+-]\d{2})(\d{2})$", iso)
            if m:
                iso = iso[: m.start()] + m.group(1) + ":" + m.group(2)
            dt = datetime.fromisoformat(iso)
        else:
            base = re.sub(r"\.\d+$", "", re.sub(r" +", " ", text))
            dt = datetime.strptime(f"{year} {base}", "%Y %b %d %H:%M:%S")
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def _record(dt: datetime, host: str, source_type: str, base_level: str,
            code: str, msg: str, raw: str) -> dict:
    msg = redact(clean(msg).strip())
    return {
        "ts": int(dt.timestamp()),
        "timestamp": dt.isoformat(timespec="seconds"),
        "host": clean(host),
        "source_type": source_type,
        "base_level": base_level,
        "error_code": clean(code or ""),
        "message": msg,
        "raw": redact(clean(raw)),
    }


def _find_code(msg: str) -> str:
    m = RE_KV_CODE.search(msg) or RE_GENERIC_CODE.search(msg)
    return m.group(1) if m else ""


def parse_line(line: str, year: int, tz: timezone) -> dict | None:
    """解析單行；無法解析回傳 None。"""
    raw = line.rstrip("\r\n")
    text = raw.strip()
    if not text:
        return None

    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            ts_raw = obj.get("timestamp") or obj.get("ts") or obj.get("time")
            dt = parse_ts(str(ts_raw), year, tz) if ts_raw else None
            host = str(obj.get("host") or obj.get("hostname") or "").strip()
            msg = str(obj.get("message") or obj.get("msg") or "").strip()
            if dt is None or not host or not msg:
                return None
            word = str(obj.get("level") or obj.get("severity") or "").upper()
            level = WORD_LEVEL.get(word) or level_from_message(msg)
            code = str(obj.get("code") or obj.get("error_code") or "") or _find_code(msg)
            rec = _record(dt, host, "app_json", level, code, msg, raw)
            cell = next((obj[k] for k in ("cell_id", "cellId", "cell", "cellLocalId", "cell_num", "cellName", "nci", "pci") if obj.get(k) is not None), "")
            rec["cell_id"] = redact(clean(str(cell))).strip() if isinstance(cell, (str, int)) else ""
            return rec
        return None

    m = RE_NET.match(text)
    if m:
        dt = parse_ts(m.group("ts"), year, tz)
        if dt is None:
            return None
        return _record(dt, m.group("host"), "network", syslog_severity_to_level(int(m.group("sev"))),
                       m.group("code"), m.group("msg"), raw)

    m = RE_APP.match(text)
    if m:
        dt = parse_ts(m.group("ts"), year, tz)
        if dt is None:
            return None
        msg = m.group("msg")
        hm = RE_KV_HOST.search(msg)
        host = hm.group(1) if hm else m.group("app")
        code = _find_code(msg)
        text_only = RE_KV_CODE.sub("", RE_KV_HOST.sub("", msg))
        return _record(dt, host, "app", WORD_LEVEL[m.group("level")], code, re.sub(r" {2,}", " ", text_only), raw)

    m = RE_SYSLOG.match(text)
    if m:
        dt = parse_ts(m.group("ts"), year, tz)
        if dt is None:
            return None
        msg = m.group("msg")
        if m.group("pri") is not None:
            level = syslog_severity_to_level(int(m.group("pri")) % 8)
        else:
            level = level_from_message(msg)
        return _record(dt, m.group("host"), "syslog", level, _find_code(msg), msg, raw)

    return None


def parse_lines(lines, year: int, tz: timezone, source: str = "") -> tuple[list[dict], list[dict]]:
    """回傳（已解析紀錄, 無法解析的行）。空白行與 告警列表的框線、表頭不計入任何一方。"""
    records, unparsed = [], []
    listing = Session(source, tz)
    for number, line in enumerate(lines, start=1):
        line = RE_ANSI.sub("", line)
        if not line.strip():
            continue
        alarm = listing.feed(line)
        if alarm is True:
            continue
        if alarm:
            rec = _record(alarm["dt"], alarm["host"], "alarm_listing", alarm["level"], alarm["problem"],
                          alarm["message"], line.rstrip("\r\n"))
            rec["object"] = redact(clean(alarm["object"]))
        else:
            rec = parse_line(line, year, tz)
        if rec is None:
            unparsed.append({"source": source, "line_number": number, "raw": redact(clean(line.rstrip("\r\n")))})
        else:
            rec["source"] = source
            rec["line_number"] = number
            records.append(rec)
    return records, unparsed
