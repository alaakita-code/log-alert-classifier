"""人工判斷流程：規則無法辨識的事件交由人員判斷，累積足夠且一致的紀錄後，才核准自動分類。

流程：mark → write_queue → （人員填寫）→ import_decisions → status → approve
階段：累積中 → 可進入觀察 → 觀察中（observe，只比對不生效）→ 可轉為自動 → 自動分類（enforce）
每次進階都需人員核准；自動分類後若抽查出現不同判斷，狀態會提示退回。
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import LEVEL_RANK
from .classifier import categories

UNMATCHED, SPOT_CHECK = "unmatched", "spot_check"
REASON_TEXT = {UNMATCHED: "規則無法辨識", SPOT_CHECK: "抽查已分類事件"}
MODES = ("observe", "enforce", "off")
QUEUE_COLUMNS = ["event_id", "review_reason", "level", "host", "count", "first_seen", "sample_message",
                 "auto_category", "llm_category", "human_category", "reviewer", "note", "signature"]
LEDGER_COLUMNS = ["event_id", "review_reason", "signature", "host", "level", "sample_message",
                  "auto_category", "human_category", "reviewer", "reviewed_at", "note"]


class ReviewError(ValueError):
    """人工判斷檔或核准條件不符。"""


def learned_id(signature: str) -> str:
    return "HUMAN-" + hashlib.sha1(signature.encode("utf-8")).hexdigest()[:8]


def apply_learned(events: list[dict], cfg: dict) -> None:
    """已核准的特徵套用到規則未命中的事件。只改類別，不改嚴重度；observe 不生效。"""
    for ev in events:
        entry = None if ev["rule_id"] else cfg.get("_learned", {}).get(ev["signature"])
        if entry and entry["mode"] == "enforce":
            ev.update(rule_id=learned_id(ev["signature"]), category=entry["category"])


def mark(events: list[dict], cfg: dict) -> None:
    """標出需要人員處理的事件：達門檻而規則未命中者全數列入，已分類者依比例抽查。"""
    floor = LEVEL_RANK[cfg["review"]["min_level"]]
    matched = []
    for ev in events:
        ev["review_reason"] = ""
        if LEVEL_RANK[ev["level"]] < floor:
            continue
        if ev["rule_id"]:
            matched.append(ev)
        else:
            ev["review_reason"] = UNMATCHED
    # 事件編號為雜湊值，依編號取樣等同隨機，且相同 log 每次抽到相同事件
    size = math.ceil(len(matched) * cfg["review"]["spot_check_percent"] / 100)
    for ev in sorted(matched, key=lambda e: e["event_id"])[:size]:
        ev["review_reason"] = SPOT_CHECK


def pending(events: list[dict]) -> list[dict]:
    """待處理清單：無法辨識者在前，抽查在後，各自依優先序排列。"""
    return sorted((e for e in events if e["review_reason"]), key=lambda e: (e["review_reason"] != UNMATCHED, e["rank"]))


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, columns, extrasaction="ignore", lineterminator="\n", restval="")
    writer.writeheader()
    writer.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))


def _read(path: Path, columns: set[str]) -> list[dict]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp950", errors="replace")     # Excel 另存 CSV 時的繁體中文編碼
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    if rows and columns - set(rows[0]):
        raise ReviewError("檔案缺少欄位：" + ", ".join(sorted(columns - set(rows[0]))))
    return rows


def write_queue(events: list[dict], path: Path) -> int:
    rows = [{**e, "auto_category": e["category"] if e["rule_id"] else ""} for e in pending(events)]
    _write(path, QUEUE_COLUMNS, rows)
    return len(rows)


def load_ledger(path: Path) -> list[dict]:
    return _read(path, set(LEDGER_COLUMNS)) if path.is_file() else []


def import_decisions(source: Path, ledger: Path, cfg: dict, now: datetime | None = None) -> dict:
    """把填好的清單併入判斷紀錄。任何一列有誤時整批不寫入；同一事件只計一次。"""
    allowed, stamp = set(categories(cfg)), (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    rows = load_ledger(ledger)
    known = {row["event_id"]: row for row in rows}
    result = {"added": 0, "blank": 0, "repeated": 0, "conflicts": []}
    problems = []
    for number, row in enumerate(_read(source, set(QUEUE_COLUMNS)), start=2):
        choice, reviewer = (row["human_category"] or "").strip().lower(), (row["reviewer"] or "").strip()
        if not choice:
            result["blank"] += 1
        elif choice not in allowed:
            problems.append(f"第 {number} 列的類別「{choice}」不在清單內")
        elif not reviewer:
            problems.append(f"第 {number} 列未填 reviewer")
        elif row["event_id"] in known:
            same = known[row["event_id"]]["human_category"] == choice
            result["repeated"] += same
            if not same:
                result["conflicts"].append(row["event_id"])
        else:
            known[row["event_id"]] = {**row, "human_category": choice, "reviewer": reviewer, "reviewed_at": stamp}
            rows.append(known[row["event_id"]])
            result["added"] += 1
    if problems:
        raise ReviewError("；".join(problems[:5]) + "。可用類別：" + ", ".join(sorted(allowed)))
    if result["added"]:
        _write(ledger, LEDGER_COLUMNS, rows)
    return result


def status(ledger: list[dict], cfg: dict) -> list[dict]:
    """逐一特徵統計判斷紀錄，並指出目前可進行的下一步。"""
    need, learned = cfg["review"]["promote"], cfg.get("_learned", {})
    groups: dict[str, list[dict]] = {}
    for row in ledger:
        if row["review_reason"] == UNMATCHED or row["signature"] in learned:
            groups.setdefault(row["signature"], []).append(row)
    out = []
    for signature, rows in groups.items():
        top, votes = Counter(r["human_category"] for r in rows).most_common(1)[0]
        item = {"signature": signature, "category": top, "cases": len(rows), "agreement": votes / len(rows),
                "hosts": len({r["host"] for r in rows}), "mode": "", "ready": ""}
        entry = learned.get(signature)
        if entry:
            later = [r for r in rows if r["reviewed_at"] > entry["approved_at"]]
            differ = sum(r["human_category"] != entry["category"] for r in later)
            item.update(mode=entry["mode"], category=entry["category"], observed=len(later), differ=differ)
            if differ:
                item["state"] = f"核准後有 {differ} 筆判斷不同，應停用並重新檢視"
            elif entry["mode"] == "enforce":
                item["state"] = "自動分類中"
            elif len(later) >= need["min_observed"]:
                item.update(state="可轉為自動分類", ready="enforce")
            else:
                item["state"] = f"觀察中（{len(later)}／{need['min_observed']}）"
        else:
            missing = []
            if item["cases"] < need["min_cases"]:
                missing.append(f"筆數 {item['cases']}／{need['min_cases']}")
            if item["agreement"] < need["min_agreement"]:
                missing.append(f"一致率 {item['agreement']:.0%}，需 {need['min_agreement']:.0%}")
            if item["hosts"] < need["min_hosts"]:
                missing.append(f"設備數 {item['hosts']}／{need['min_hosts']}")
            item["state"] = "累積中（" + "、".join(missing) + "）" if missing else "可進入觀察"
            item["ready"] = "" if missing else "observe"
        out.append(item)
    return sorted(out, key=lambda i: (not i["ready"], -i["cases"], i["signature"]))


def load_learned(path: Path, allowed: set[str]) -> dict[str, dict]:
    if not path.is_file():
        return {}
    entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    for entry in entries:
        missing = [k for k in ("signature", "category", "mode", "approved_by", "approved_at") if not entry.get(k)]
        if missing or entry["mode"] not in MODES[:2] or entry["category"] not in allowed:
            raise ValueError(f"{path.name} 內容有誤：{entry.get('signature', '?')}")
    return {entry["signature"]: entry for entry in entries}


def approve(signature: str, mode: str, approver: str, ledger: list[dict], cfg: dict, path: Path,
            now: datetime | None = None) -> dict:
    """核准進入下一階段。條件未達時拒絕；off 為停用，隨時可執行。"""
    learned = dict(cfg.get("_learned", {}))
    if not approver.strip():
        raise ReviewError("需填寫核准人")
    if mode == "off":
        if not learned.pop(signature, None):
            raise ReviewError("此特徵目前未啟用")
        entry = {"signature": signature, "mode": "off"}
    else:
        item = next((i for i in status(ledger, cfg) if i["signature"] == signature), None)
        if not item or item["ready"] != mode:
            raise ReviewError(f"尚未達到 {mode} 的條件：{item['state'] if item else '沒有判斷紀錄'}")
        entry = {"signature": signature, "category": item["category"], "mode": mode, "cases": item["cases"],
                 "approved_by": approver.strip(),
                 "approved_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")}
        learned[signature] = entry
    text = "# 由人工判斷紀錄核准的分類，以 python -m lac review approve 維護。\n"
    path.write_text(text + yaml.safe_dump(list(learned.values()), allow_unicode=True, sort_keys=False),
                    encoding="utf-8", newline="\n")
    cfg["_learned"] = learned
    return entry
