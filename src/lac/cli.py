"""命令列介面：python -m lac <指令>"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import ADVISORY_NOTICE, bridge, classifier, evaluate, evidence, llm, migrate, outage, outputs, review, store
from .pipeline import DEFAULT_RULES, load_rules, location_text
from .samples import write_samples
from .service import analyze_texts


def cmd_samples(args) -> int:
    for path in write_samples(Path(args.out)):
        print(f"已產生 {path}")
    return 0


def cmd_analyze(args) -> int:
    cfg = load_rules(args.rules)
    sources = {}
    for name in args.files:
        path = Path(name)
        if not path.is_file():
            print(f"找不到檔案：{name}", file=sys.stderr)
            return 2
        sources[path.name] = path.read_text(encoding="utf-8", errors="replace")
    result = analyze_texts(sources, cfg, year=args.year)
    if args.ollama_model:
        done = llm.apply(result["events"], args.ollama_model, args.ollama_url, args.ollama_top)
        print(f"Ollama 改寫說明：成功 {done} 筆，其餘保留規則式說明")

    if args.llm_model:
        try:
            done = classifier.apply(result["events"], cfg, args.llm_model, args.llm_url)
        except classifier.LLMError as exc:
            done = {"sent": 0, "done": 0, "errors": [str(exc)]}
        print(f"LLM 類別建議：送出 {done['sent']} 筆，取得 {done['done']} 筆")
        for problem in done["errors"]:
            print(f"LLM 錯誤（其餘結果不受影響）：{problem}", file=sys.stderr)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    outputs.write_csv(result["events"], out / "events.csv")
    outputs.write_json(result, out / "events.json")
    outputs.write_html(result, out / "report.html")
    review.write_queue(result["events"], out / "review_queue.csv")
    bundle = evidence.write_files(result, sources, out)
    conn = store.connect(out / "lac.db")
    run_id = store.save_run(conn, result)
    conn.close()
    manifest = bridge.write_files(result["events"], cfg, out) if not args.no_bridge else None

    stats = result["stats"]
    print(f"run {run_id}：{stats['total_lines']} 行，已解析 {stats['parsed_lines']}，"
          f"無法解析 {stats['unparsed_lines']}，去重後事件 {stats['event_count']}")
    print("各優先級事件數：" + json.dumps(stats["events_by_priority"], ensure_ascii=False))
    for ev in result["events"][: args.top]:
        print(f"  {ev['rank']:>2}. {ev['priority']} {ev['level']:<8} 分數 {ev['priority_score']:>3} "
              f"x{ev['count']:<3} {ev['host']} {(location_text(ev) + ' ').lstrip()}{ev['canonical'] or ev['sample_message'][:50]}")
    if manifest:
        print(f"平台匯入檔：{manifest['exported_rows']} 筆，{len(manifest['files'])} 個檔案，"
              f"低於 {manifest['min_level']} 而略過 {manifest['skipped_below_min_level']} 筆")
    print(f"待人工處理：{stats['review_unmatched']} 筆，另抽查 {stats['review_spot_check']} 筆（review_queue.csv）")
    print(f"證據包：{len(bundle['timeline'])} 筆事件，{len(bundle['refs'])} 個可引用行號（evidence.md）")
    print(f"輸出目錄：{out}")
    print(ADVISORY_NOTICE)
    return 0


def cmd_outage(args) -> int:
    try:
        sources = {name: Path(name).read_text(encoding="utf-8", errors="replace") for name in args.files}
        print(outage.to_text(outage.view(sources, load_rules(args.rules), args.at, args.hours)))
    except (OSError, ValueError) as exc:
        print(f"無法查看：{exc}", file=sys.stderr)
        return 2
    return 0


def cmd_check(args) -> int:
    try:
        data = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
        problems = evidence.check_answer(Path(args.answer).read_text(encoding="utf-8-sig"), data)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"無法核對：{exc}", file=sys.stderr)
        return 2
    for text in problems:
        print(text)
    if not problems:
        print("行號與欄位核對相符（不代表推論正確，仍需人員判斷）")
    return 1 if problems else 0


def cmd_evaluate(args) -> int:
    cfg = load_rules(args.rules)
    try:
        report = evaluate.evaluate(evaluate.load_labels(args.labels, cfg), cfg, args.llm_model, args.llm_url)
    except (OSError, ValueError, classifier.LLMError) as exc:
        print(f"評測失敗：{exc}", file=sys.stderr)
        return 2
    evaluate.write_report(report, Path(args.out))
    data = report["dataset"]
    print(f"標註 {data['total']} 筆，已人工覆核 {data['reviewed']} 筆")
    for name, res in report["results"].items():
        print(f"  {name:<7} {res['correct']}/{res['total']}  準確率 {res['accuracy']:.1%}  無回覆 {res['no_answer']}")
    for problem in report["llm_errors"]:
        print(f"LLM 錯誤：{problem}", file=sys.stderr)
    print(f"報告：{Path(args.out) / 'evaluation.md'}")
    return 1 if report["llm_errors"] else 0


def cmd_migrate(args) -> int:
    try:
        report = migrate.migrate(args.source, args.target)
    except (migrate.MigrationError, RuntimeError) as exc:
        print(f"搬遷失敗：{exc}", file=sys.stderr)
        return 1
    for item in report:
        print(f"  {item['table']:<9} 來源 {item['source']:>6} 筆，目標 {item['target']:>6} 筆，"
              f"內容相符（{item['sha256'][:12]}）")
    print("搬遷完成，全部資料表核對相符")
    return 0


def cmd_push(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        print(f"找不到檔案：{args.file}", file=sys.stderr)
        return 2
    try:
        result = bridge.push_file(args.url, path)
    except bridge.PushError as exc:
        print(f"送出失敗：{exc}", file=sys.stderr)
        return 1
    print(f"送出 {result['sent']} 筆：匯入 {result['imported']}，重複略過 {result['duplicates']}，"
          f"格式不符 {result['rejected']}")
    for text in result["warnings"]:
        print(f"平台提醒：{text}", file=sys.stderr)
    for text in result["reasons"]:
        print(f"格式不符：{text}", file=sys.stderr)
    return 1 if result["rejected"] else 0


def cmd_review(args) -> int:
    cfg, ledger = load_rules(args.rules), Path(args.ledger)
    try:
        if args.action == "import":
            done = review.import_decisions(Path(args.file), ledger, cfg)
            print(f"新增 {done['added']} 筆，未填 {done['blank']} 筆，先前已匯入 {done['repeated']} 筆")
            for event_id in done["conflicts"]:
                print(f"與既有判斷不同，保留原紀錄：{event_id}", file=sys.stderr)
            return 1 if done["conflicts"] else 0
        if args.action == "approve":
            target = Path(args.rules or DEFAULT_RULES).with_name("learned.yaml")
            entry = review.approve(args.signature, args.mode, args.by, review.load_ledger(ledger), cfg, target)
            print(f"已設為 {entry['mode']}：{entry['signature']}")
            return 0
        rows = review.status(review.load_ledger(ledger), cfg)
    except (OSError, review.ReviewError) as exc:
        print(f"人工判斷流程：{exc}", file=sys.stderr)
        return 2
    if not rows:
        print("尚無人工判斷紀錄")
    for row in rows:
        print(f"  {row['cases']:>3} 筆  {row['category']:<16} 一致 {row['agreement']:>4.0%}  {row['state']}\n"
              f"       特徵：{row['signature']}")
    return 0


def _add_llm_options(parser) -> None:
    parser.add_argument("--llm-model", nargs="?", const=classifier.DEFAULT_MODEL, default=None,
                        help=f"啟用 LLM API 分類，省略名稱時採用 {classifier.DEFAULT_MODEL}；"
                             f"金鑰由環境變數 {classifier.KEY_ENV} 提供")
    parser.add_argument("--llm-url", default=classifier.DEFAULT_URL)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lac", description="Log 解析、告警分類、去重與優先序")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("samples", help="產生模擬 log")
    p.add_argument("--out", default="samples")
    p.set_defaults(func=cmd_samples)

    p = sub.add_parser("analyze", help="分析 log 並輸出 CSV、JSON、HTML、SQLite 與平台匯入檔")
    p.add_argument("files", nargs="+")
    p.add_argument("--out", default="out")
    p.add_argument("--rules", default=None, help="規則檔路徑，預設 config/rules.yaml")
    p.add_argument("--year", type=int, default=None, help="log 時間未帶年份時採用的年份")
    p.add_argument("--top", type=int, default=10, help="終端機列出的事件筆數")
    p.add_argument("--no-bridge", action="store_true", help="不產生平台匯入檔")
    p.add_argument("--ollama-model", default=None, help="啟用 Ollama 改寫說明並指定模型名稱")
    p.add_argument("--ollama-url", default="http://localhost:11434")
    p.add_argument("--ollama-top", type=int, default=10)
    _add_llm_options(p)
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("outage", help="依站台失連時間列出前後的異常")
    p.add_argument("files", nargs="+")
    p.add_argument("--at", required=True, help="失連時間，例如 \"2026-12-27 17:00\"")
    p.add_argument("--hours", type=float, default=24, help="失連前後各看幾小時，預設 24")
    p.add_argument("--rules", default=None)
    p.set_defaults(func=cmd_outage)

    p = sub.add_parser("check", help="核對分析回答引用的行號是否存在於證據包")
    p.add_argument("answer", help="回答的文字檔")
    p.add_argument("--evidence", default="out/evidence.json")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("evaluate", help="以標註資料計算規則、LLM 與混合式的分類準確率")
    p.add_argument("--labels", default="data/eval/labels.csv")
    p.add_argument("--rules", default=None)
    p.add_argument("--out", default="out")
    _add_llm_options(p)
    p.set_defaults(func=cmd_evaluate)

    p = sub.add_parser("review", help="人工判斷流程：匯入判斷、檢視累積情況、核准自動分類")
    actions = p.add_subparsers(dest="action", required=True)
    for name, text in (("import", "匯入填好的 review_queue.csv"), ("status", "各特徵的累積情況與可進行的下一步"),
                       ("approve", "核准進入觀察或自動分類，或停用")):
        a = actions.add_parser(name, help=text)
        a.add_argument("--ledger", default="review/decisions.csv", help="判斷紀錄檔")
        a.add_argument("--rules", default=None)
        a.set_defaults(func=cmd_review)
        if name == "import":
            a.add_argument("--file", default="out/review_queue.csv")
        if name == "approve":
            a.add_argument("--signature", required=True)
            a.add_argument("--mode", required=True, choices=review.MODES)
            a.add_argument("--by", required=True, help="核准人")

    p = sub.add_parser("migrate", help="把資料庫全部內容搬到空的目標資料庫並逐表核對")
    p.add_argument("--from", dest="source", required=True, help="SQLite 檔案路徑或 postgresql://")
    p.add_argument("--to", dest="target", required=True, help="SQLite 檔案路徑或 postgresql://")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("push", help="把平台匯入檔送到 OSS Alarm Intelligence 匯入端點",
                       description=f"Token 由環境變數 {bridge.TOKEN_ENV} 提供，不接受命令列參數。")
    p.add_argument("--url", required=True, help="完整端點網址，例如 https://<網域>/api/alarms/import")
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_push)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
