"""分析服務：命令列、API 與儀表板共用的進入點。"""
from __future__ import annotations

from collections import Counter
from datetime import datetime

from . import ADVISORY_NOTICE, LEVELS, __version__
from .parsers import parse_lines, parse_offset
from .pipeline import run
from .review import SPOT_CHECK, UNMATCHED


def analyze_texts(sources: dict[str, str], cfg: dict, year: int | None = None) -> dict:
    """sources 為「來源名稱 → log 全文」。回傳事件、逐筆分類結果、無法解析的行與統計。"""
    tz = parse_offset(cfg["default_utc_offset"])
    year = year or datetime.now(tz).year
    records, unparsed = [], []
    for name, text in sources.items():
        recs, bad = parse_lines(text.splitlines(), year, tz, source=name)
        records.extend(recs)
        unparsed.extend(bad)
    events, classified = run(records, cfg)
    level_lines = Counter(r["level"] for r in classified)
    level_events = Counter(e["level"] for e in events)
    stats = {
        "tool_version": __version__,
        "total_lines": len(records) + len(unparsed),
        "parsed_lines": len(records),
        "unparsed_lines": len(unparsed),
        "event_count": len(events),
        "dedup_window_seconds": int(cfg["dedup_window_seconds"]),
        "lines_by_level": {lv: level_lines.get(lv, 0) for lv in LEVELS},
        "events_by_level": {lv: level_events.get(lv, 0) for lv in LEVELS},
        "events_by_priority": dict(sorted(Counter(e["priority"] for e in events).items())),
        "review_unmatched": sum(e["review_reason"] == UNMATCHED for e in events),
        "review_spot_check": sum(e["review_reason"] == SPOT_CHECK for e in events),
        "sources": sorted(sources),
        "advisory_notice": ADVISORY_NOTICE,
    }
    return {"events": events, "records": classified, "unparsed": unparsed, "stats": stats}
