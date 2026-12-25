"""資料搬遷：把一個資料庫的全部內容複製到空的目標資料庫，並逐表核對。

流程：確認來源存在 → 確認目標為空 → 複製 → 比對筆數與內容雜湊 → 全部相符才提交。
來源只讀取，不修改。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import store


class MigrationError(RuntimeError):
    """搬遷未完成；目標資料庫維持原狀。"""


def read_table(db: store.Database, table: str) -> list[tuple]:
    columns = store.TABLES[table]
    return [tuple(row[c] for c in columns)
            for row in db.execute(f"SELECT {', '.join(columns)} FROM {table}")]


def fingerprint(rows: list[tuple]) -> str:
    """與列順序無關的內容雜湊；在程式端排序，不受兩種資料庫的定序規則影響。"""
    lines = sorted(json.dumps(row, ensure_ascii=False) for row in rows)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def migrate(source: str | Path, target: str | Path) -> list[dict]:
    if not store.is_postgres_target(source) and not Path(source).is_file():
        raise MigrationError(f"找不到來源資料庫：{source}")
    src, dst = store.connect(source), store.connect(target)
    try:
        report = []
        with dst.transaction():
            for table in store.TABLES:
                if dst.execute(f"SELECT 1 AS found FROM {table} LIMIT 1").fetchone():
                    raise MigrationError(f"目標資料表 {table} 已有資料，停止搬遷")
            for table in store.TABLES:
                rows = read_table(src, table)
                dst.insert(table, rows)
                copied = read_table(dst, table)
                item = {"table": table, "source": len(rows), "target": len(copied), "sha256": fingerprint(rows)}
                if len(rows) != len(copied) or item["sha256"] != fingerprint(copied):
                    raise MigrationError(f"資料表 {table} 核對不符，已取消全部寫入")
                report.append(item)
            if dst.is_postgres and report[0]["source"]:
                # 沿用原編號寫入後，自動編號需移到最大值之後
                dst.execute("SELECT setval(pg_get_serial_sequence('runs', 'id'), (SELECT MAX(id) FROM runs))")
        return report
    finally:
        src.close()
        dst.close()
