"""輸出：CSV、JSON 與單檔 HTML 報告。"""
from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd

from . import ADVISORY_NOTICE, LEVELS
from .pipeline import location_text
from .review import REASON_TEXT, UNMATCHED, pending

EVENT_COLUMNS = [
    "rank", "priority", "priority_score", "level", "host", "site_id", "category", "error_code",
    "rule_id", "count", "first_seen", "last_seen", "score_severity", "score_frequency",
    "score_scope", "related_hosts", "summary", "possible_cause", "suggested_action",
    "summary_source", "sample_message", "event_id",
    "llm_category", "llm_reason", "llm_source", "review_reason",
    "first_ref", "last_ref", "cell_id", "unit_id",
]


# 儀表板欄位：順序即顯示順序，判讀所需欄位在前，識別與計分欄位在後
DISPLAY_COLUMNS = {
    "rank": "順位", "priority": "優先級", "level": "嚴重度", "host": "設備", "summary": "事件說明",
    "count": "次數", "possible_cause": "可能原因", "suggested_action": "建議處理",
    "priority_score": "分數", "first_seen": "首次時間", "last_seen": "最後時間", "site_id": "站點", "cell_id": "小區", "unit_id": "單元",
    "category": "類別", "related_hosts": "關聯設備", "error_code": "錯誤碼", "rule_id": "規則",
    "score_severity": "嚴重度分數", "score_frequency": "頻率分數", "score_scope": "影響範圍分數",
    "event_id": "事件編號",
}


def display_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """events_frame 的顯示版本：調整欄位順序並換成中文欄名，不改變內容。"""
    return frame[list(DISPLAY_COLUMNS)].rename(columns=DISPLAY_COLUMNS)


def bar_spec(order: list[str]) -> dict:
    """長條圖規格：縱軸自 0 起、只標整數、依指定順序排列；未啟用縮放，捲動頁面不會改變座標。"""
    return {
        "height": 260,
        "mark": {"type": "bar", "color": "#3f6f6a"},
        "encoding": {
            "x": {"field": "name", "type": "nominal", "sort": order, "title": None, "axis": {"labelAngle": 0}},
            "y": {"field": "value", "type": "quantitative", "title": None,
                  "scale": {"zero": True}, "axis": {"tickMinStep": 1, "format": "d"}},
            "tooltip": [{"field": "name", "title": "項目"}, {"field": "value", "title": "數量"}],
        },
    }


def events_frame(events: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame(events, columns=EVENT_COLUMNS)
    if not frame.empty:
        frame["related_hosts"] = frame["related_hosts"].map(lambda hosts: ";".join(hosts))
    return frame


def write_csv(events: list[dict], path: Path) -> Path:
    events_frame(events).to_csv(path, index=False, encoding="utf-8-sig")
    return path


def write_json(result: dict, path: Path) -> Path:
    payload = {
        "stats": result["stats"],
        "events": [{k: ev[k] for k in EVENT_COLUMNS} for ev in result["events"]],
        "unparsed": result["unparsed"],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _bar_rows(counts: dict, order: list[str]) -> str:
    top = max(list(counts.values()) + [1])
    rows = []
    for name in order:
        value = counts.get(name, 0)
        width = round(100 * value / top)
        rows.append(
            f'<div class="bar-row"><span class="bar-name">{html.escape(name)}</span>'
            f'<span class="bar-track"><span class="bar-fill" style="width:{width}%"></span></span>'
            f'<span class="bar-value">{value}</span></div>'
        )
    return "".join(rows)


_CSS = """
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:#f6f3ec;color:#2b2a27;font:16px/1.6 system-ui,-apple-system,"Noto Sans TC","Microsoft JhengHei",sans-serif}
main{max-width:1080px;margin:0 auto;padding:20px 16px 48px}
h1{font-size:1.5rem;margin:8px 0 4px}h2{font-size:1.1rem;margin:28px 0 10px}
.meta{color:#5d5a52;font-size:.9rem}
.notice{background:#fff8e1;border-left:4px solid #b7791f;padding:10px 14px;margin:16px 0;font-size:.95rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-top:14px}
.tile{background:#fffdf8;border:1px solid #e2dccd;border-radius:10px;padding:12px 14px}
.tile b{display:block;font-size:1.6rem;line-height:1.2}.tile span{color:#5d5a52;font-size:.85rem}
.grid2{display:grid;grid-template-columns:1fr;gap:16px}
@media(min-width:760px){.grid2{grid-template-columns:1fr 1fr}}
.panel{background:#fffdf8;border:1px solid #e2dccd;border-radius:10px;padding:14px}
.bar-row{display:grid;grid-template-columns:84px 1fr 44px;align-items:center;gap:8px;margin:6px 0;font-size:.9rem}
.bar-track{background:#ece6d8;border-radius:4px;height:14px;overflow:hidden;display:block}
.bar-fill{display:block;height:100%;background:#3f6f6a;border-radius:4px}
.bar-value{text-align:right;font-variant-numeric:tabular-nums}
.event{background:#fffdf8;border:1px solid #e2dccd;border-radius:10px;padding:14px;margin:10px 0}
.event header{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}
.tag{border:1px solid #8a8577;border-radius:999px;padding:0 10px;font-size:.8rem;white-space:nowrap}
.tag.p1,.tag.critical{background:#7a2e22;border-color:#7a2e22;color:#fff}
.tag.p2,.tag.error{background:#f3d9cf;border-color:#a5533f}
.tag.p3,.tag.warning{background:#f6e7bf;border-color:#a8842a}
.event h3{font-size:1rem;margin:8px 0 4px;overflow-wrap:anywhere}
.event dl{display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:8px 0 0;font-size:.92rem}
.event dt{color:#5d5a52;white-space:nowrap}.event dd{margin:0;overflow-wrap:anywhere}
code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.85rem;background:#efe9db;padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%;font-size:.88rem}td,th{border-bottom:1px solid #e2dccd;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
.scroll{overflow-x:auto}
.review{list-style:none;margin:0;padding:0}.review li{background:#fffdf8;border:1px solid #e2dccd;border-left:4px solid #b7791f;border-radius:6px;padding:10px 12px;margin:8px 0;display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline}
.review b{overflow-wrap:anywhere}.review code{flex-basis:100%}
"""


def _review_block(events: list[dict]) -> str:
    """待人工處理清單；只列前 50 筆，完整內容見 review_queue.csv。"""
    esc, items = html.escape, pending(events)
    if not items:
        return '<h2>待人工處理</h2><p class="meta">目前沒有需要人工判斷的事件。</p>'
    rows = "".join(
        f'<li><span class="tag {e["level"].lower()}">{e["level"]}</span> <b>{esc(e["host"])}</b>'
        f'<span class="meta">{REASON_TEXT[e["review_reason"]]}'
        f'{"，目前類別 " + esc(e["category"]) if e["rule_id"] else ""}，{e["count"]} 次</span>'
        f'<code>{esc(e["sample_message"])}</code></li>' for e in items[:50])
    unmatched = sum(e["review_reason"] == UNMATCHED for e in items)
    return (f'<h2>待人工處理（無法辨識 {unmatched} 筆，抽查 {len(items) - unmatched} 筆）</h2><p class="meta">請在 review_queue.csv 填寫 '
            f'human_category 與 reviewer。</p><ul class="review">{rows}</ul>')


def render_html(result: dict, title: str = "Log 告警分類報告") -> str:
    stats = result["stats"]
    events = result["events"]
    esc = html.escape
    tiles = "".join(
        f'<div class="tile"><b>{value}</b><span>{esc(label)}</span></div>'
        for label, value in (
            ("log 總行數", stats["total_lines"]),
            ("已解析", stats["parsed_lines"]),
            ("無法解析", stats["unparsed_lines"]),
            ("去重後事件", stats["event_count"]),
            ("P1 事件", stats["events_by_priority"].get("P1", 0)),
            ("待人工處理", stats["review_unmatched"]),
        )
    )
    cards = []
    for ev in events:
        related = "、".join(ev["related_hosts"]) or "無"
        suggestion = (
            f'<dt>LLM 類別建議</dt><dd>{esc(ev["llm_category"])}：{esc(ev["llm_reason"])}'
            f'（{esc(ev["llm_source"])}，待人工確認）</dd>' if ev["llm_category"] else ""
        )
        heading = ev["canonical"] or ev["sample_message"][:80]
        cards.append(
            f'<article class="event"><header>'
            f'<span class="tag {ev["priority"].lower()}">{ev["priority"]}</span>'
            f'<span class="tag {ev["level"].lower()}">{ev["level"]}</span>'
            f'<span class="meta">第 {ev["rank"]} 順位，分數 {ev["priority_score"]}'
            f'（嚴重度 {ev["score_severity"]}＋頻率 {ev["score_frequency"]}＋影響範圍 {ev["score_scope"]}）</span>'
            f'</header><h3>{esc(ev["host"])}{"｜" + esc(location_text(ev)) if location_text(ev) else ""}｜{esc(heading)}</h3><dl>'
            f'<dt>事件說明</dt><dd>{esc(ev["summary"])}</dd>'
            f'<dt>可能原因</dt><dd>{esc(ev["possible_cause"])}</dd>'
            f'<dt>建議處理</dt><dd>{esc(ev["suggested_action"])}</dd>'
            f'<dt>說明來源</dt><dd>{esc(ev["summary_source"])}（輔助分析）</dd>'
            f'<dt>站點／類別</dt><dd>{esc(ev["site_id"])}／{esc(ev["category"])}</dd>'
            f'{suggestion}'
            f'<dt>關聯設備</dt><dd>{esc(related)}</dd>'
            f'<dt>原始訊息</dt><dd><code>{esc(ev["sample_message"])}</code></dd>'
            f'<dt>log 位置</dt><dd><code>{esc(ev["first_ref"])}</code>'
            f'{" 至 <code>" + esc(ev["last_ref"]) + "</code>" if ev["count"] > 1 else ""}</dd>'
            f'<dt>事件編號</dt><dd><code>{esc(ev["event_id"])}</code></dd>'
            f'</dl></article>'
        )
    unparsed_rows = "".join(
        f'<tr><td>{esc(u["source"])}</td><td>{u["line_number"]}</td><td><code>{esc(u["raw"])}</code></td></tr>'
        for u in result["unparsed"][:50]
    )
    unparsed_block = (
        f'<div class="scroll"><table><thead><tr><th>來源</th><th>行號</th><th>內容</th></tr></thead>'
        f'<tbody>{unparsed_rows}</tbody></table></div>' if unparsed_rows else '<p class="meta">無。</p>'
    )
    priority_order = sorted(stats["events_by_priority"]) or ["P1"]
    return (
        '<!DOCTYPE html><html lang="zh-Hant-TW"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{esc(title)}</title><style>{_CSS}</style></head><body><main>'
        f'<h1>{esc(title)}</h1>'
        f'<p class="meta">來源：{esc("、".join(stats["sources"]))}｜去重時間窗 {stats["dedup_window_seconds"]} 秒｜'
        f'工具版本 {esc(stats["tool_version"])}</p>'
        f'<p class="notice">{esc(ADVISORY_NOTICE)}</p>'
        f'<div class="tiles">{tiles}</div>{_review_block(events)}'
        '<div class="grid2"><section><h2>各嚴重度的 log 行數</h2><div class="panel">'
        f'{_bar_rows(stats["lines_by_level"], list(reversed(LEVELS)))}</div></section>'
        '<section><h2>各優先級的事件數</h2><div class="panel">'
        f'{_bar_rows(stats["events_by_priority"], priority_order)}</div></section></div>'
        f'<h2>優先處理清單（共 {len(events)} 筆）</h2>{"".join(cards) or "<p class=meta>無事件。</p>"}'
        f'<h2>無法解析的行（共 {stats["unparsed_lines"]} 行，最多列出 50 行）</h2>{unparsed_block}'
        '</main></body></html>'
    )


def write_html(result: dict, path: Path) -> Path:
    path.write_text(render_html(result), encoding="utf-8")
    return path
