"""分類、去重聚合、優先序與輔助說明。全部為純函式，不含 I/O。"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import yaml

from . import LEVEL_RANK, LEVELS

DEFAULT_RULES = Path(__file__).resolve().parents[2] / "config" / "rules.yaml"
REQUIRED_RULE_KEYS = ("id", "pattern", "category", "scope", "min_level", "canonical", "cause", "action")


def load_rules(path: str | Path | None = None) -> dict:
    """讀取並檢查規則檔；規則有誤時直接報錯，不帶著錯誤規則繼續執行。"""
    path = Path(path) if path else DEFAULT_RULES
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    seen = set()
    for rule in cfg.get("event_rules", []):
        missing = [k for k in REQUIRED_RULE_KEYS if not rule.get(k)]
        if missing:
            raise ValueError(f"規則 {rule.get('id', '?')} 缺少欄位：{', '.join(missing)}")
        if rule["id"] in seen:
            raise ValueError(f"規則 id 重複：{rule['id']}")
        seen.add(rule["id"])
        if rule["min_level"] not in LEVELS:
            raise ValueError(f"規則 {rule['id']} 的 min_level 不在 {LEVELS}")
        if rule["scope"] not in cfg["scope_score"]:
            raise ValueError(f"規則 {rule['id']} 的 scope 不在 scope_score 定義內")
        rule["_re"] = re.compile(rule["pattern"], re.IGNORECASE)
    from . import classifier, review      # 延後載入，避免循環引用
    cfg["_learned"] = review.load_learned(path.with_name("learned.yaml"), set(classifier.categories(cfg)))
    cfg["_site_re"] = re.compile(cfg["site_id_pattern"])
    for key, name in (("cell_id_patterns", "小區"), ("unit_id_patterns", "無線單元")):
        if not cfg.get(key):
            raise ValueError(f"規則檔缺少 {key}，不同{name}會被誤併")
        cfg[f"_{key}"] = [re.compile(p, re.IGNORECASE) for p in cfg[key]]
    return cfg


def site_of(host: str, cfg: dict) -> str:
    m = cfg["_site_re"].match(host)
    return m.group(1) if m else host


def _identify(message: str, patterns: list[re.Pattern], joiner: str) -> str:
    """採用第一條有符合的寫法；提到多個對象時依出現順序以逗號相連，沒有則為空字串。"""
    for pattern in patterns:
        found = [joiner.join(filter(None, m.groups())).upper() for m in pattern.finditer(message)]
        if found:
            return ",".join(dict.fromkeys(found))
    return ""


def cell_of(message: str, cfg: dict) -> str:
    """小區編號，例如 1 或 MRBTS-1/LNBTS-1/LNCEL-1。"""
    return _identify(message, cfg["_cell_id_patterns"], "/")


def unit_of(message: str, cfg: dict) -> str:
    """無線單元或載波，例如 RRU-1 或 SECTORCARRIER-2。"""
    return _identify(message, cfg["_unit_id_patterns"], "-")


def location_text(event: dict) -> str:
    """設備以下的位置，供畫面與說明使用，例如「小區 1 RRU-2」。舊版儲存的事件可能沒有這些欄位。"""
    cell = f"小區 {event['cell_id']}" if event.get("cell_id") else ""
    return " ".join(filter(None, (cell, event.get("unit_id"))))


_RE_VARIABLE = re.compile(
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b|0x[0-9a-f]+|\d+", re.IGNORECASE
)


def fingerprint(message: str) -> str:
    """把訊息中的數字、IP、MAC 換成佔位符，讓同型訊息得到相同特徵。"""
    return _RE_VARIABLE.sub("#", message).strip().lower()[:160]


def classify(record: dict, cfg: dict) -> dict:
    """套用事件規則，回傳加上 level、rule_id、category、signature 的新紀錄。"""
    out = dict(record)
    target = f"{record['error_code']} {record['message']}"
    level = record["base_level"]
    out.update(rule_id="", category="unclassified", scope="device", canonical="")
    for rule in cfg["event_rules"]:
        if rule["_re"].search(target):
            if LEVEL_RANK[rule["min_level"]] > LEVEL_RANK[level]:
                level = rule["min_level"]
            out.update(rule_id=rule["id"], category=rule["category"], scope=rule["scope"],
                       canonical=rule["canonical"])
            break
    out["level"] = level
    out["site_id"] = site_of(record["host"], cfg)
    out["cell_id"] = (record.get("cell_id") or "").upper() or cell_of(record["message"], cfg)
    out["unit_id"] = unit_of(record["message"], cfg)
    if not out["cell_id"] and not out["unit_id"]:
        out["unit_id"] = record.get("object", "").upper()      # 列表已寫明告警物件，不同物件各自獨立
    out["signature"] = record["error_code"] or out["rule_id"] or fingerprint(record["message"])
    return out


def aggregate(records: list[dict], cfg: dict) -> list[dict]:
    """去重聚合：同一 host、同一小區、同一單元、同一 signature，自首筆起算的時間窗內只產生一筆事件。

    時間窗為 [first_ts, first_ts + window)，超出後同一鍵值另開新事件。
    """
    window = int(cfg["dedup_window_seconds"])
    open_events: dict[tuple, dict] = {}
    events: list[dict] = []
    for rec in sorted(records, key=lambda r: (r["ts"], r.get("source", ""), r.get("line_number", 0))):
        ref = f"{rec.get('source', '')}:L{rec.get('line_number', 0)}"
        key = (rec["host"], rec["signature"], rec["cell_id"], rec["unit_id"])
        ev = open_events.get(key)
        if ev is not None and rec["ts"] - ev["first_ts"] < window:
            ev["count"] += 1
            ev["last_ts"] = rec["ts"]
            ev["last_seen"] = rec["timestamp"]
            ev["last_ref"] = ref
            if LEVEL_RANK[rec["level"]] > LEVEL_RANK[ev["level"]]:
                ev["level"] = rec["level"]
            continue
        # 沒有小區與單元的事件沿用原編號，既有判斷紀錄仍可對應
        part = "".join(f"|{k}={rec[f'{k}_id']}" for k in ("cell", "unit") if rec[f"{k}_id"])
        digest = hashlib.sha1(f"{key[0]}|{key[1]}|{rec['ts']}{part}".encode("utf-8")).hexdigest()[:10]
        ev = {
            "event_id": "EVT-" + digest,
            "host": rec["host"],
            "site_id": rec["site_id"],
            "cell_id": rec["cell_id"],
            "unit_id": rec["unit_id"],
            "signature": rec["signature"],
            "error_code": rec["error_code"],
            "rule_id": rec["rule_id"],
            "category": rec["category"],
            "scope": rec["scope"],
            "canonical": rec["canonical"],
            "level": rec["level"],
            "count": 1,
            "first_ts": rec["ts"],
            "last_ts": rec["ts"],
            "first_seen": rec["timestamp"],
            "last_seen": rec["timestamp"],
            "first_ref": ref,
            "last_ref": ref,
            "sample_message": rec["message"],
            "source_type": rec["source_type"],
        }
        open_events[key] = ev
        events.append(ev)
    return events


def prioritize(events: list[dict], cfg: dict) -> list[dict]:
    """依嚴重度、頻率、影響範圍計分並排序。分數各組成保留在事件內，供人員檢視。"""
    window = int(cfg["dedup_window_seconds"])
    tiers = sorted(cfg["priority_tiers"].items(), key=lambda kv: -kv[1])
    for ev in events:
        related = {
            other["host"] for other in events
            if other is not ev
            and other["site_id"] == ev["site_id"]
            and other["category"] == ev["category"]
            and other["host"] != ev["host"]
            and other["first_ts"] <= ev["last_ts"] + window
            and other["last_ts"] >= ev["first_ts"] - window
        }
        sev = cfg["severity_score"][ev["level"]]
        freq = min(int(cfg["frequency_score_cap"]), round(10 * math.log2(ev["count"])))
        scope = cfg["scope_score"][ev["scope"]] + min(
            int(cfg["related_host_cap"]), int(cfg["related_host_score"]) * len(related))
        ev["related_hosts"] = sorted(related)
        ev["score_severity"] = sev
        ev["score_frequency"] = freq
        ev["score_scope"] = scope
        ev["priority_score"] = sev + freq + scope
        ev["priority"] = next((name for name, floor in tiers if ev["priority_score"] >= floor), "P4")
    events.sort(key=lambda e: (-e["priority_score"], e["first_ts"], e["event_id"]))
    for rank, ev in enumerate(events, start=1):
        ev["rank"] = rank
    return events


def annotate(events: list[dict], cfg: dict) -> list[dict]:
    """以規則檔內容產生事件說明、可能原因、建議處理（輔助分析）。"""
    by_id = {r["id"]: r for r in cfg["event_rules"]}
    for ev in events:
        rule = by_id.get(ev["rule_id"])
        title = ev["canonical"] or ev["sample_message"][:80]
        code = f"（{ev['error_code']}）" if ev["error_code"] else ""
        if ev["count"] > 1:
            span = f"{ev['first_seen']} 至 {ev['last_seen']} 共 {ev['count']} 筆"
        else:
            span = f"{ev['first_seen']} 1 筆"
        where = " ".join(filter(None, (ev["host"], location_text(ev))))
        ev["summary"] = f"{where} 出現「{title}」{code}，{span}。"
        ev["possible_cause"] = (rule["cause"] if rule else "依人工判斷紀錄分類，未另行說明原因。" if ev["rule_id"]
                                else "尚無對應規則，需人員判讀原始訊息。")
        ev["suggested_action"] = rule["action"] if rule else "檢視原始 log 前後文，確認是否需要新增規則。"
        ev["summary_source"] = "rule"
        ev["advisory"] = True
        ev.update(llm_category="", llm_reason="", llm_source="")
    return events


def run(records: list[dict], cfg: dict) -> tuple[list[dict], list[dict]]:
    """完整流程：分類 → 去重聚合 → 優先序 → 輔助說明 → 標出待人工處理。回傳（事件, 逐筆分類結果）。"""
    from . import review
    classified = [classify(r, cfg) for r in records]
    events = aggregate(classified, cfg)
    review.apply_learned(events, cfg)
    events = annotate(prioritize(events, cfg), cfg)
    review.mark(events, cfg)
    return events, classified
