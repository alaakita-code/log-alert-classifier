"""FastAPI 服務。啟動：uvicorn lac.api:app --app-dir src

資料庫由環境變數 LAC_DB 指定：SQLite 檔案路徑（預設 out/lac.db）或 postgresql://。
"""
from __future__ import annotations

import os

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import ADVISORY_NOTICE, LEVELS, __version__, bridge, outputs, store
from .pipeline import load_rules
from .service import analyze_texts

app = FastAPI(title="log-alert-classifier", version=__version__)
CFG = load_rules(os.environ.get("LAC_RULES"))
LAST_RESULT: dict = {}


def _conn():
    return store.connect(os.environ.get("LAC_DB", "out/lac.db"))


def _latest(conn) -> int:
    run_id = store.latest_run_id(conn)
    if run_id is None:
        raise HTTPException(status_code=404, detail="尚無分析結果，請先呼叫 POST /analyze")
    return run_id


@app.get("/health")
def health() -> dict:
    return {"ok": True, "version": __version__, "rules": len(CFG["event_rules"])}


@app.post("/analyze")
async def analyze(files: list[UploadFile] = File(...), year: int | None = None) -> dict:
    sources = {}
    for upload in files:
        sources[upload.filename or "upload.log"] = (await upload.read()).decode("utf-8", errors="replace")
    result = analyze_texts(sources, CFG, year=year)
    conn = _conn()
    run_id = store.save_run(conn, result)
    conn.close()
    LAST_RESULT.clear()
    LAST_RESULT.update(result)
    return {"run_id": run_id, "stats": result["stats"], "top": result["events"][:10]}


@app.get("/events")
def events(level: str | None = None, priority: str | None = None, limit: int = 100) -> dict:
    if level and level not in LEVELS:
        raise HTTPException(status_code=400, detail=f"level 需為 {', '.join(LEVELS)} 之一")
    conn = _conn()
    run_id = _latest(conn)
    rows = store.load_events(conn, run_id, level=level, priority=priority, limit=limit)
    conn.close()
    return {"run_id": run_id, "count": len(rows), "advisory_notice": ADVISORY_NOTICE, "events": rows}


@app.get("/events/{event_id}")
def event_detail(event_id: str) -> dict:
    conn = _conn()
    run_id = _latest(conn)
    rows = [e for e in store.load_events(conn, run_id) if e["event_id"] == event_id]
    conn.close()
    if not rows:
        raise HTTPException(status_code=404, detail="找不到事件")
    return rows[0]


@app.get("/export/alarms.csv", response_class=PlainTextResponse)
def export_alarms() -> str:
    """最新一次分析的平台匯入 CSV（未拆檔；超過單批上限時請改用命令列匯出）。"""
    conn = _conn()
    rows, _ = bridge.build_rows(store.load_events(conn, _latest(conn)), CFG)
    conn.close()
    return bridge.rows_to_csv(rows)


@app.get("/report", response_class=HTMLResponse)
def report() -> str:
    if not LAST_RESULT:
        raise HTTPException(status_code=404, detail="服務啟動後尚未執行分析，請先呼叫 POST /analyze")
    return outputs.render_html(LAST_RESULT)
