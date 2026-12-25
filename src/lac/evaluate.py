"""分類品質評測：以標註資料計算規則、LLM 與混合式的準確率。

混合式＝規則命中時採用規則，未命中時採用 LLM，與正式流程的使用方式一致。
LLM 未回覆或回覆無效的筆數計為錯誤，不從分母排除。
同一現象可能對應多個合理類別時，記於 also_accept（以 | 分隔）；
accuracy 將其視為正確，strict_accuracy 只計主要類別，兩者一併列出。
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from . import classifier
from .pipeline import classify

COLUMNS = ("id", "error_code", "message", "expected_category", "also_accept", "ambiguous", "label_note", "reviewed_by")
NO_ANSWER = "(no answer)"


def accepted(row: dict) -> set[str]:
    """該筆可接受的類別：主要類別加上 also_accept。"""
    return {row["expected_category"], *filter(None, row.get("also_accept", "").split("|"))}


def load_labels(path: str | Path, cfg: dict) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or set(COLUMNS) - set(rows[0]):
        raise ValueError("標註檔欄位需為：" + ", ".join(COLUMNS))
    allowed = classifier.categories(cfg)
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("標註檔的 id 重複")
    for row in rows:
        unknown = accepted(row) - set(allowed)
        if unknown:
            raise ValueError(f"{row['id']} 的類別不在清單內：{', '.join(sorted(unknown))}")
    return rows


def predict_rules(rows: list[dict], cfg: dict) -> dict[str, str]:
    out = {}
    for row in rows:
        record = {"error_code": row["error_code"], "message": row["message"], "base_level": "INFO", "host": "eval"}
        category = classify(record, cfg)["category"]
        out[row["id"]] = classifier.OTHER if category == "unclassified" else category
    return out


def score(rows: list[dict], predictions: dict[str, str]) -> dict:
    """計算準確率、各類別 precision／recall（以主要類別計）與錯誤清單。"""
    pairs = [(r, predictions.get(r["id"], NO_ANSWER)) for r in rows]
    correct = sum(p in accepted(r) for r, p in pairs)
    strict = sum(r["expected_category"] == p for r, p in pairs)
    expected = Counter(r["expected_category"] for r, _ in pairs)
    predicted = Counter(p for _, p in pairs)
    hits = Counter(p for r, p in pairs if r["expected_category"] == p)
    return {
        "total": len(rows), "correct": correct, "accuracy": round(correct / len(rows), 4),
        "strict_correct": strict, "strict_accuracy": round(strict / len(rows), 4),
        "no_answer": predicted[NO_ANSWER],
        "by_category": {
            name: {"support": n, "recall": round(hits[name] / n, 4),
                   "precision": round(hits[name] / predicted[name], 4) if predicted[name] else None}
            for name, n in sorted(expected.items())},
        "errors": [{"id": r["id"], "message": r["message"], "expected": r["expected_category"],
                    "predicted": p, "ambiguous": r["ambiguous"]}
                   for r, p in pairs if p not in accepted(r)],
    }


def evaluate(rows: list[dict], cfg: dict, model: str | None = None,
             base_url: str = classifier.DEFAULT_URL, wait: float = 5.0) -> dict:
    rules = predict_rules(rows, cfg)
    report = {
        "dataset": {"total": len(rows), "reviewed": sum(bool(r["reviewed_by"].strip()) for r in rows),
                    "ambiguous": sum(bool(r["ambiguous"].strip()) for r in rows)},
        "model": model, "llm_errors": [], "results": {"rules": score(rows, rules)}}
    if model:
        found, report["llm_errors"] = classifier.classify_items(rows, cfg, model, base_url, wait)
        llm = {key: value["category"] for key, value in found.items()}
        hybrid = {r["id"]: rules[r["id"]] if rules[r["id"]] != classifier.OTHER
                  else llm.get(r["id"], NO_ANSWER) for r in rows}
        report["results"]["llm"] = score(rows, llm)
        report["results"]["hybrid"] = score(rows, hybrid)
        report["llm_predictions"] = found
    return report


def to_markdown(report: dict) -> str:
    data = report["dataset"]
    lines = ["# 分類品質評測", "",
             f"資料 {data['total']} 筆，已人工覆核 {data['reviewed']} 筆，標示為有歧義 {data['ambiguous']} 筆。",
             f"LLM 模型：{report['model'] or '未執行（NOT RUN）'}", ""]
    if data["reviewed"] < data["total"]:
        lines += ["> 標註尚未全部經人工覆核，數值為暫定。", ""]
    lines += ["| 方法 | 正確 | 準確率 | 只計主要類別 | 無回覆 |", "|---|---|---|---|---|"]
    for name, res in report["results"].items():
        lines.append(f"| {name} | {res['correct']}／{res['total']} | {res['accuracy']:.1%} | {res['strict_accuracy']:.1%} | {res['no_answer']} |")
    for name, res in report["results"].items():
        lines += ["", f"## {name}：各類別", "", "| 類別 | 筆數 | recall | precision |", "|---|---|---|---|"]
        for cat, m in res["by_category"].items():
            precision = "—" if m["precision"] is None else f"{m['precision']:.0%}"
            lines.append(f"| {cat} | {m['support']} | {m['recall']:.0%} | {precision} |")
        lines += ["", f"### {name}：分類錯誤（{len(res['errors'])} 筆）", "",
                  "| id | 訊息 | 標註 | 預測 | 歧義 |", "|---|---|---|---|---|"]
        for e in res["errors"]:
            text = e["message"].replace("|", "\\|")
            lines.append(f"| {e['id']} | {text} | {e['expected']} | {e['predicted']} | {e['ambiguous']} |")
    if report["llm_errors"]:
        lines += ["", "## LLM 呼叫錯誤", ""] + [f"- {e}" for e in report["llm_errors"]]
    return "\n".join(lines) + "\n"


def write_report(report: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "evaluation.md").write_text(to_markdown(report), encoding="utf-8")
