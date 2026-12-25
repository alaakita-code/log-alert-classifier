"""選用功能：以本機 Ollama 模型改寫事件說明。

預設不啟用。啟用後僅改寫 summary、possible_cause、suggested_action 三個文字欄位，
不影響嚴重度、去重與優先序。任何失敗都保留規則式說明。送出的訊息已先經過機敏值遮蔽。
"""
from __future__ import annotations

import json
import urllib.request

PROMPT = (
    "你是維運值班助理。請依下列事件資料，用繁體中文（台灣用語）輸出 JSON，"
    "只包含 summary、possible_cause、suggested_action 三個字串欄位，每欄不超過 60 字，"
    "不得編造資料中沒有的設備或數值。\n事件資料：\n"
)
FIELDS = ("summary", "possible_cause", "suggested_action")


def summarize_event(event: dict, model: str, base_url: str = "http://localhost:11434",
                    timeout: int = 30) -> dict | None:
    facts = {k: event[k] for k in ("host", "site_id", "level", "category", "error_code", "count",
                                   "first_seen", "last_seen", "sample_message")}
    payload = json.dumps({
        "model": model, "stream": False, "format": "json",
        "prompt": PROMPT + json.dumps(facts, ensure_ascii=False),
    }).encode("utf-8")
    request = urllib.request.Request(base_url.rstrip("/") + "/api/generate", data=payload,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = json.loads(response.read().decode("utf-8")).get("response", "")
        data = json.loads(text)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k].strip() for k in FIELDS):
        return None
    return {k: data[k].strip() for k in FIELDS}


def apply(events: list[dict], model: str, base_url: str = "http://localhost:11434",
          top_n: int = 10) -> int:
    """改寫前 top_n 筆事件的說明，回傳成功筆數。"""
    done = 0
    for event in events[:top_n]:
        result = summarize_event(event, model, base_url)
        if result:
            event.update(result)
            event["summary_source"] = "ollama:" + model
            done += 1
    return done
