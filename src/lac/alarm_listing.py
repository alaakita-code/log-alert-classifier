"""解析設備管理工具匯出的現存告警列表（文字檔，含時間）。

告警行本身沒有設備名稱與時區，需由前文取得：
  - 設備：最近一次出現的連線訊息或提示字元；都沒有時採用檔名
  - 時區：表頭的 (Local) 或 (UTC)；未標示時視為 Local，採用預設時區
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import PurePath

LEVELS = {"C": "CRITICAL", "M": "ERROR", "m": "WARNING", "w": "WARNING"}

RE_CONNECTED = re.compile(r"^Connected to \S+ \(.*?\b(?:MeContext|ManagedElement)=(?!1\b)([\w.\-]+)")
RE_PROMPT = re.compile(r"^([\w.\-]+)>(?:\s+(.*)|$)")
RE_HEADER = re.compile(r"^Date & Time \((Local|UTC)\)\s+S\s+Specific Problem\b")
RE_FRAME = re.compile(r"^(?:={20,}|>>> Total: \d+ Alarms\b.*|Nr of active alarms are: \d+|Starting to retrieve active alarms)$")
RE_ALARM = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+([CMmw])\s+(\S.*)$")
RE_OBJECT = re.compile(r"(?:^|\s)((?:[A-Za-z]\w*=[^,\s()]+,)*[A-Za-z]\w*=[^,\s()]+)")


class Session:
    """逐行讀取同一來源；feed() 回傳告警欄位、True（非告警的列表文字）或 None（不是告警列表內容）。"""

    def __init__(self, source: str, tz: timezone):
        self.local = self.tz = tz
        stem = re.sub(r"^\d{6}-\d{6}_", "", PurePath(source.replace("\\", "/")).stem)  # 檔名開頭的日期時間
        self.host = re.sub(r"[^\w.\-]+", "-", stem).strip("-") or "unknown"
        self.seen: set[tuple] = set()

    def feed(self, line: str) -> dict | bool | None:
        text = line.strip()
        if m := RE_ALARM.match(text):
            return self._alarm(text, *m.groups())
        if m := RE_HEADER.match(text):
            self.tz = timezone.utc if m.group(1) == "UTC" else self.local
            return True
        if m := RE_CONNECTED.match(text):
            self.host = m.group(1)
            return True
        if m := RE_PROMPT.match(text):
            self.host = m.group(1)
            return True if re.fullmatch(r"[\w+\-]*", m.group(2) or "") else None  # 單一指令字不列為無法解析
        return True if RE_FRAME.match(text) else None

    def _alarm(self, text: str, when: str, severity: str, body: str) -> dict | bool | None:
        try:
            dt = datetime.strptime(when, "%Y-%m-%d %H:%M:%S").replace(tzinfo=self.tz)
        except ValueError:
            return None
        # 時間為告警發生時間；同一檔案重複匯出會再次列出同一筆，不可累加次數
        key = (self.host, dt, text)
        if key in self.seen:
            return True
        self.seen.add(key)
        obj = RE_OBJECT.search(body)
        problem = body[:obj.start()] if obj else body.split(" (")[0]
        return {
            "dt": dt.astimezone(self.local), "host": self.host, "level": LEVELS[severity],
            "problem": re.sub(r"\s+", " ", problem).strip(), "object": obj.group(1) if obj else "",
            "message": re.sub(r"\s+", " ", body),
        }
