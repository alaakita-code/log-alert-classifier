"""站台失連查看：依失連時間列出前後的異常，並標出高溫、冷氣、風扇、斷電、電池等字樣。

只列出紀錄，不判定原因；標記不影響告警分類與優先順序。
"""
from __future__ import annotations

import re
from datetime import datetime

from . import LEVEL_RANK
from .parsers import parse_lines, parse_offset
from .pipeline import classify

CLEARED = re.compile(r"\b(restored|cleared|recovered|ceased|back to normal|returned to normal)\b|恢復|解除|復電", re.IGNORECASE)


def parse_time(text: str, tz) -> datetime:
    try:
        when = datetime.fromisoformat(text.strip().replace("/", "-"))
    except ValueError:
        raise ValueError("失連時間格式為 YYYY-MM-DD HH:MM") from None
    return when.astimezone(tz) if when.tzinfo else when.replace(tzinfo=tz)


def _marks(text: str, patterns: dict) -> list[str]:
    done = "解除" if CLEARED.search(text) else ""
    return [name + (done if name != "重啟" else "") for name, rx in patterns.items() if rx.search(text)]


def view(sources: dict[str, str], cfg: dict, at: str, hours: float = 24) -> dict:
    """回傳失連前後各 hours 小時內，警告以上或有標記的紀錄；同側的相同訊息合併計次。"""
    if not cfg.get("outage_marks"):
        raise ValueError("規則檔缺少 outage_marks")
    if not hours > 0:
        raise ValueError("時間範圍須大於 0 小時")
    patterns = {name: re.compile(p, re.IGNORECASE) for name, p in cfg["outage_marks"].items()}
    tz = parse_offset(cfg["default_utc_offset"])
    when = parse_time(at, tz)
    cut, records, unread = when.timestamp(), [], 0
    for name, text in sources.items():
        found, bad = parse_lines(text.splitlines(), when.year, tz, source=name)
        records += found
        unread += len(bad)
    near = sorted((r for r in records if abs(r["ts"] - cut) <= hours * 3600), key=lambda r: r["ts"])
    rows: dict[tuple, dict] = {}
    for rec in near:
        rec = classify(rec, cfg)
        marks = _marks(f"{rec['error_code']} {rec['message']}", patterns)
        if not marks and LEVEL_RANK[rec["level"]] < LEVEL_RANK["WARNING"]:
            continue
        side = "before" if rec["ts"] < cut else "after"
        key = (side, rec["host"], rec["message"])
        if key in rows:
            rows[key].update(count=rows[key]["count"] + 1, last_time=rec["timestamp"])
            continue
        rows[key] = {
            "side": side, "time": rec["timestamp"], "last_time": rec["timestamp"], "count": 1, "host": rec["host"],
            "level": rec["level"], "marks": marks, "message": rec["message"],
            "ref": (f"{rec['source']}:" if len(sources) > 1 else "") + f"L{rec['line_number']}",
        }
    return {"at": when.isoformat(), "hours": hours, "rows": list(rows.values()),
            "in_range": len(near), "outside": len(records) - len(near), "unread": unread}


def _clock(stamp: str) -> str:
    return stamp[5:16].replace("T", " ").replace("-", "/")


def to_text(data: dict) -> str:
    lines = []
    for side in ("before", "after"):
        rows = [r for r in data["rows"] if r["side"] == side]
        if side == "after":
            lines.append(f"{_clock(data['at'])}  ── 失連 ──")
        for r in rows:
            mark = f"（{'、'.join(r['marks'])}）" if r["marks"] else ""
            again = f"，共 {r['count']} 次至 {_clock(r['last_time'])}" if r["count"] > 1 else ""
            lines.append(f"{_clock(r['time'])}  {r['message']}{mark}{again}  {r['host']} {r['ref']}")
    if not data["in_range"]:
        lines.append(f"前後 {data['hours']:g} 小時：這段時間沒有 Log")
    elif not data["rows"]:
        lines.append(f"前後 {data['hours']:g} 小時：有 Log，但沒有列出異常")
    if data["outside"]:
        lines.append(f"另有 {data['outside']} 行不在前後 {data['hours']:g} 小時內")
    if data["unread"]:
        lines.append(f"另有 {data['unread']} 行看不懂時間或格式，未列入")
    return "\n".join(lines)
