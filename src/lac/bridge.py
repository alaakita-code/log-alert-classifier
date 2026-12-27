"""銜接 OSS Alarm Intelligence：把去重後的事件匯出成該平台可匯入的告警 CSV。

平台匯入合約（v1.4.3，依平台 repo 的 workers/routes/ingest.js、workers/lib/auth.js、workers/lib/normalize.js）：
  - 端點 POST /api/alarms/import，multipart 表單欄位名稱為 file
  - 需帶標頭 X-Ingest-Token，缺少或錯誤時回應 401
  - CSV 欄位 site_id、description、severity、timestamp
  - severity 為 critical、major、minor、warning 之一
  - 單批上限 5000 筆且檔案不超過 2 MB，超過任一項需拆檔
  - 平台以 site_id＋description＋timestamp 判定重複，重複者計入 skipped
  - 回應的 imported＋skipped 等於送出筆數
Token 只從環境變數 OSS_INGEST_TOKEN 讀取，不寫入輸出與錯誤訊息，也不隨重新導向送往其他網址。
本模組只產生檔案與送出請求，不修改平台程式。
"""
from __future__ import annotations

import csv
import http.client
import io
import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import LEVEL_RANK, __version__

CSV_HEADER = ["site_id", "description", "severity", "timestamp"]
TOKEN_ENV = "OSS_INGEST_TOKEN"
TOKEN_HEADER = "X-Ingest-Token"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
DUPLICATE_PREFIX = "重複告警"      # 平台回報重複列時的固定開頭


class PushError(RuntimeError):
    """送出失敗；訊息不含 Token。"""


def build_rows(events: list[dict], cfg: dict) -> tuple[list[dict], int]:
    """回傳（匯出列, 因嚴重度低於門檻而略過的事件數）。"""
    bridge = cfg["bridge"]
    floor = LEVEL_RANK[bridge["min_level"]]
    rows, skipped = [], 0
    for ev in sorted(events, key=lambda e: (e["first_ts"], e["event_id"])):
        if LEVEL_RANK[ev["level"]] < floor:
            skipped += 1
            continue
        parts = [ev["canonical"] or ev["sample_message"][:120], ev["host"]]
        if ev.get("cell_id"):        # 舊版儲存的事件沒有此欄位
            parts.append(f"cell {ev['cell_id']}")
        if ev.get("unit_id"):
            parts.append(ev["unit_id"])
        if ev["error_code"]:
            parts.append(ev["error_code"])
        parts.append(f"x{ev['count']}")
        rows.append({
            "site_id": ev["site_id"],
            "description": " | ".join(parts),
            "severity": bridge["severity_map"][ev["level"]],
            "timestamp": ev["first_seen"],
        })
    return rows, skipped


def rows_to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_HEADER, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def split_rows(rows: list[dict], max_rows: int, max_bytes: int) -> list[list[dict]]:
    """依筆數與檔案大小上限分批；兩項上限皆由平台訂定。"""
    header = len(rows_to_csv([]).encode("utf-8"))
    chunks: list[list[dict]] = []
    size = 0
    for row in rows:
        row_bytes = len(rows_to_csv([row]).encode("utf-8")) - header
        if not chunks or len(chunks[-1]) >= max_rows or size + row_bytes > max_bytes:
            chunks.append([])
            size = header
        chunks[-1].append(row)
        size += row_bytes
    return chunks


def write_files(events: list[dict], cfg: dict, out_dir: Path) -> dict:
    """依單批上限拆檔寫出，並產生 manifest。沒有可匯出的事件時不產生 CSV。"""
    rows, skipped = build_rows(events, cfg)
    max_rows, max_bytes = int(cfg["bridge"]["max_rows_per_file"]), int(cfg["bridge"]["max_bytes_per_file"])
    files = []
    for number, chunk in enumerate(split_rows(rows, max_rows, max_bytes), start=1):
        path = out_dir / f"alarm_export_{number:03d}.csv"
        path.write_bytes(rows_to_csv(chunk).encode("utf-8"))   # 不經換行轉換，各作業系統的檔案大小一致
        files.append({"file": path.name, "rows": len(chunk)})
    manifest = {
        "target": "OSS Alarm Intelligence /api/alarms/import",
        "exported_rows": len(rows),
        "skipped_below_min_level": skipped,
        "min_level": cfg["bridge"]["min_level"],
        "max_rows_per_file": max_rows,
        "max_bytes_per_file": max_bytes,
        "files": files,
    }
    (out_dir / "alarm_export_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def build_multipart(filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----lac" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟隨重新導向。預設行為會把 Token 標頭一併送往新網址。"""

    def redirect_request(self, *args, **kwargs):
        return None


def read_token() -> str:
    """從環境變數讀取 Token。先檢查字元，避免底層函式庫的錯誤訊息帶出內容。"""
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        raise PushError(f"未設定環境變數 {TOKEN_ENV}，未送出任何資料")
    if not all("!" <= char <= "~" for char in token):
        raise PushError(f"環境變數 {TOKEN_ENV} 含有空白、換行或非英數符號，請重新設定；未送出任何資料")
    return token


def check_url(url: str) -> None:
    """Token 只經 HTTPS 送出；http 僅限本機測試。"""
    try:
        parts = urlsplit(url)
        allowed = parts.hostname and (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK))
    except ValueError:
        allowed = False
    if not allowed:
        raise PushError("網址需以 https:// 開頭（http:// 僅限本機），未送出任何資料")


def _http_problem(status: int, raw: bytes) -> str:
    """把平台的錯誤回應轉成說明文字。"""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    if status == 401:
        return f"平台拒絕（HTTP 401）：Token 錯誤，請確認環境變數 {TOKEN_ENV} 與平台設定相同"
    if 300 <= status < 400:
        return f"網址被重新導向（HTTP {status}），已停止且未轉送 Token；請改用最終網址"
    detail = " ".join(str(data[key]) for key in ("code", "error") if data.get(key))
    return f"平台回應 HTTP {status}：{detail[:300] or '沒有可讀的錯誤說明，請確認網址'}"


def push_file(url: str, path: Path, timeout: int = 30) -> dict:
    """把一個匯出檔送到平台匯入端點，核對筆數後回傳結果。

    回傳 sent、imported、duplicates、rejected（重複以外的略過筆數）、reasons、warnings。
    """
    token = read_token()
    check_url(url)
    content = path.read_bytes()
    sent = sum(1 for _ in csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline="")))
    body, content_type = build_multipart(path.name, content)
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": content_type, TOKEN_HEADER: token,
        "User-Agent": f"log-alert-classifier/{__version__}"})
    # http 只用於本機，不經代理伺服器
    handlers = [_NoRedirect] + ([urllib.request.ProxyHandler({})] if urlsplit(url).scheme == "http" else [])
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise PushError(_http_problem(exc.code, exc.read()).replace(token, "****")) from None
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        raise PushError(f"連線失敗（{type(reason).__name__}）。平台可能已收到資料；"
                        "以同一檔案重送不會重複新增") from None
    result = _summarise(_parse_reply(raw), sent)
    # 只遮蔽要顯示的文字，不改動回應結構
    for key in ("reasons", "warnings"):
        result[key] = [str(text).replace(token, "****") for text in result[key]]
    return result


def _parse_reply(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("ok") is not True \
            or not all(type(data.get(key)) is int for key in ("imported", "skipped")):
        raise PushError("回應不是平台的匯入結果，請確認網址是否為 /api/alarms/import")
    return data


def _summarise(data: dict, sent: int) -> dict:
    imported, skipped = data["imported"], data["skipped"]
    if imported + skipped != sent:
        raise PushError(f"筆數不符：送出 {sent} 筆，平台匯入 {imported} 筆、略過 {skipped} 筆")
    # 全部重複時平台只列出前 20 筆原因，格式錯誤排在最前面，因此重複筆數以相減計算
    reasons = [str(item.get("error", "")) for item in data.get("errors") or []]
    reasons = [reason for reason in reasons if not reason.startswith(DUPLICATE_PREFIX)]
    return {"sent": sent, "imported": imported, "duplicates": skipped - len(reasons),
            "rejected": len(reasons), "reasons": reasons[:5], "warnings": data.get("warnings") or []}
