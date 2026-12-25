"""銜接 OSS Alarm Intelligence：把去重後的事件匯出成該平台可匯入的告警 CSV。

平台匯入合約（依平台 repo 的 workers/lib/normalize.js 與 workers/routes/ingest.js）：
  - 端點 POST /api/alarms/import，multipart 表單欄位名稱為 file
  - CSV 欄位 site_id、description、severity、timestamp
  - severity 為 critical、major、minor、warning 之一
  - 單批上限 5000 筆，超過需拆檔
  - 平台以 site_id＋description＋timestamp 判定重複
本模組只產生檔案與送出請求，不修改平台程式。
"""
from __future__ import annotations

import csv
import io
import json
import urllib.request
import uuid
from pathlib import Path

from . import LEVEL_RANK

CSV_HEADER = ["site_id", "description", "severity", "timestamp"]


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


def write_files(events: list[dict], cfg: dict, out_dir: Path) -> dict:
    """依單批上限拆檔寫出，並產生 manifest。沒有可匯出的事件時不產生 CSV。"""
    rows, skipped = build_rows(events, cfg)
    size = int(cfg["bridge"]["max_rows_per_file"])
    files = []
    for index in range(0, len(rows), size):
        chunk = rows[index:index + size]
        path = out_dir / f"alarm_export_{index // size + 1:03d}.csv"
        path.write_text(rows_to_csv(chunk), encoding="utf-8")
        files.append({"file": path.name, "rows": len(chunk)})
    manifest = {
        "target": "OSS Alarm Intelligence /api/alarms/import",
        "exported_rows": len(rows),
        "skipped_below_min_level": skipped,
        "min_level": cfg["bridge"]["min_level"],
        "max_rows_per_file": size,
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


def push_file(url: str, path: Path, timeout: int = 30) -> dict:
    """把一個匯出檔送到平台匯入端點，回傳平台的 JSON 回應。"""
    body, content_type = build_multipart(path.name, path.read_bytes())
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": content_type})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))
