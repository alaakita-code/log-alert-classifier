"""Streamlit 儀表板。啟動：streamlit run dashboard.py"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent / "src"))

from lac import ADVISORY_NOTICE, LEVELS, bridge, outage, outputs  # noqa: E402
from lac.pipeline import load_rules  # noqa: E402
from lac.samples import FILES, OUTAGES  # noqa: E402
from lac.service import analyze_texts  # noqa: E402

st.set_page_config(page_title="Log 告警分類", layout="wide")
st.title("Log 告警分類與優先處理清單")
st.info(ADVISORY_NOTICE)

cfg = load_rules()
if st.radio("功能", ["告警分類", "站台失連"], horizontal=True) == "站台失連":
    case = st.selectbox("案例", [*OUTAGES, "自行貼上"])
    example = OUTAGES.get(case)
    pasted = st.text_area("Log（模擬）" if example else "貼上 Log", example[1] if example else "", height=240,
                          key=f"log-{case}")
    left, right = st.columns(2)
    when = left.text_input("失連時間", example[0] if example else "", placeholder="2026/12/27 17:00", key=f"at-{case}")
    hours = right.number_input("前後各看幾小時", min_value=1, value=24)
    if pasted.strip() and when.strip():
        try:
            st.code(outage.to_text(outage.view({case: pasted}, cfg, when, hours)), language=None, wrap_lines=True)
        except ValueError as exc:
            st.error(str(exc))
    st.stop()

uploads = st.file_uploader("上傳 log 檔（可多選）", accept_multiple_files=True)
use_samples = st.checkbox("使用內建模擬 log", value=not uploads)

sources = {}
if uploads:
    for item in uploads:
        sources[item.name] = item.getvalue().decode("utf-8", errors="replace")
elif use_samples:
    sources = {name: builder() for name, builder in FILES.items()}

if not sources:
    st.stop()

result = analyze_texts(sources, cfg)
stats, events = result["stats"], result["events"]

cols = st.columns(5)
cols[0].metric("log 總行數", stats["total_lines"])
cols[1].metric("已解析", stats["parsed_lines"])
cols[2].metric("無法解析", stats["unparsed_lines"])
cols[3].metric("去重後事件", stats["event_count"])
cols[4].metric("P1 事件", stats["events_by_priority"].get("P1", 0))


def draw_bars(area, counts: dict, order: list[str]) -> None:
    data = pd.DataFrame({"name": order, "value": [counts.get(name, 0) for name in order]})
    area.vega_lite_chart(data, outputs.bar_spec(order), use_container_width=True)


left, right = st.columns(2)
left.subheader("各嚴重度的 log 行數")
draw_bars(left, stats["lines_by_level"], list(reversed(LEVELS)))
right.subheader("各優先級的事件數")
draw_bars(right, stats["events_by_priority"], ["P1", "P2", "P3", "P4"])

st.subheader("優先處理清單")
frame = outputs.events_frame(events)
levels = st.multiselect("嚴重度", LEVELS, default=list(LEVELS))
priorities = st.multiselect("優先級", sorted(frame["priority"].unique()), default=sorted(frame["priority"].unique()))
shown = frame[frame["level"].isin(levels) & frame["priority"].isin(priorities)]
st.dataframe(outputs.display_frame(shown), use_container_width=True, hide_index=True)

if not shown.empty:
    picked = st.selectbox("檢視事件", shown["event_id"], format_func=lambda eid: (
        shown.loc[shown["event_id"] == eid, "summary"].iloc[0]))
    event = next(e for e in events if e["event_id"] == picked)
    st.markdown(
        f"**事件說明**：{event['summary']}\n\n**可能原因**：{event['possible_cause']}\n\n"
        f"**建議處理**：{event['suggested_action']}\n\n"
        f"分數 {event['priority_score']}＝嚴重度 {event['score_severity']}＋頻率 {event['score_frequency']}"
        f"＋影響範圍 {event['score_scope']}｜說明來源：{event['summary_source']}（輔助分析）"
    )
    st.code(event["sample_message"])

st.subheader("下載")
rows, skipped = bridge.build_rows(events, cfg)
d1, d2, d3 = st.columns(3)
d1.download_button("事件 CSV", frame.to_csv(index=False).encode("utf-8-sig"), "events.csv", "text/csv")
d2.download_button("HTML 報告", outputs.render_html(result).encode("utf-8"), "report.html", "text/html")
d3.download_button("OSS Alarm Intelligence 匯入檔", bridge.rows_to_csv(rows).encode("utf-8"),
                   "alarm_export.csv", "text/csv")
st.caption(f"平台匯入檔共 {len(rows)} 筆，低於 {cfg['bridge']['min_level']} 而略過 {skipped} 筆。")

if result["unparsed"]:
    st.subheader(f"無法解析的行（{len(result['unparsed'])}）")
    st.dataframe(pd.DataFrame(result["unparsed"]).rename(
        columns={"source": "來源", "line_number": "行號", "raw": "內容"}), use_container_width=True, hide_index=True)
