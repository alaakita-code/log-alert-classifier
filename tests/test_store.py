"""儲存層與資料搬遷。同一組測試分別對 SQLite 與 PostgreSQL 執行。

PostgreSQL 測試需設定 LAC_TEST_PG（例如 postgresql://）與 PG* 連線變數；
每個測試使用獨立的 schema，不接觸既有資料。
"""
import os
import uuid

import pytest

from lac import cli, migrate, store
from lac.samples import FILES
from lac.service import analyze_texts


@pytest.fixture
def pg_target(monkeypatch):
    target = os.environ.get("LAC_TEST_PG", "")
    if not target:
        pytest.skip("未設定 LAC_TEST_PG，略過 PostgreSQL 測試")
    psycopg = pytest.importorskip("psycopg")
    from psycopg.rows import dict_row

    schema = "lac_test_" + uuid.uuid4().hex[:12]
    admin = psycopg.connect(target, autocommit=True, row_factory=dict_row)
    admin.execute(f"CREATE SCHEMA {schema}")
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
    yield target
    admin.execute(f"DROP SCHEMA {schema} CASCADE")
    admin.close()


@pytest.fixture(params=["sqlite", "postgresql"])
def target(request, tmp_path):
    return str(tmp_path / "new" / "lac.db") if request.param == "sqlite" else request.getfixturevalue("pg_target")


@pytest.fixture
def sample(cfg):
    return analyze_texts({name: build() for name, build in FILES.items()}, cfg, year=2026)


def test_round_trip_and_filters(target, sample):
    db = store.connect(target)
    assert store.latest_run_id(db) is None
    first, second = store.save_run(db, sample), store.save_run(db, sample)
    assert second > first and store.latest_run_id(db) == second
    assert store.load_events(db, first) == sample["events"]
    assert store.load_stats(db, first) == sample["stats"] and store.load_stats(db, 9999) is None
    p1 = store.load_events(db, first, priority="P1", level="CRITICAL", limit=2)
    assert len(p1) == 2 and all(e["priority"] == "P1" for e in p1)
    db.close()


def test_failed_save_leaves_nothing_behind(target, sample):
    db = store.connect(target)
    broken = {**sample, "events": [sample["events"][0], sample["events"][0]]}
    with pytest.raises(Exception):
        store.save_run(db, broken)
    assert store.latest_run_id(db) is None
    assert store.save_run(db, sample) and store.latest_run_id(db)
    db.close()


def test_reconnect_keeps_data(target, sample):
    db = store.connect(target)
    run_id = store.save_run(db, sample)
    db.close()
    db = store.connect(target)
    assert store.latest_run_id(db) == run_id
    db.close()


def test_unstorable_characters_do_not_break_the_batch(target, cfg):
    text = ("2026-11-16 08:00:10 ERROR [app] host=H1 bad \x00 byte\n"
            '{"timestamp": "2026-11-16T08:01:00+08:00", "level": "error", "host": "H\\u0000", "message": "half \\ud800"}\n'
            "broken \x00 line\n")
    result = analyze_texts({"a.log": text}, cfg, year=2026)
    db = store.connect(target)
    assert len(store.load_events(db, store.save_run(db, result))) == 2
    db.close()


def test_quotes_and_percent_are_stored_as_data(target, cfg):
    message = "100% ? %s '; DROP TABLE runs; --"
    result = analyze_texts({"a.log": f"2026-11-16 08:00:10 ERROR [app] host=H1 {message}"}, cfg, year=2026)
    db = store.connect(target)
    assert store.load_events(db, store.save_run(db, result))[0]["sample_message"] == message
    db.close()


@pytest.fixture
def source(tmp_path, sample):
    path = tmp_path / "source.db"
    db = store.connect(path)
    store.save_run(db, sample)
    store.save_run(db, sample)
    db.close()
    return path


def test_migrate_copies_everything_and_ids_continue(source, target, sample):
    report = migrate.migrate(source, target)
    assert {r["table"]: r["target"] for r in report} == {
        "runs": 2, "events": 2 * len(sample["events"]), "logs": 2 * len(sample["records"]),
        "unparsed": 2 * len(sample["unparsed"])}
    db = store.connect(target)
    assert store.load_events(db, 2) == sample["events"]
    assert store.save_run(db, sample) == 3
    db.close()


def test_migrate_refuses_non_empty_target(source, target):
    migrate.migrate(source, target)
    with pytest.raises(migrate.MigrationError, match="已有資料"):
        migrate.migrate(source, target)


def test_migrate_mismatch_rolls_back(source, target, monkeypatch):
    original = store.Database.insert
    monkeypatch.setattr(store.Database, "insert", lambda self, table, rows: original(
        self, table, rows[:-1] if table == "logs" else rows))
    with pytest.raises(migrate.MigrationError, match="logs"):
        migrate.migrate(source, target)
    db = store.connect(target)
    assert store.latest_run_id(db) is None
    db.close()


def test_migrate_missing_source_is_not_created(tmp_path, capsys):
    missing = tmp_path / "missing.db"
    assert cli.main(["migrate", "--from", str(missing), "--to", str(tmp_path / "t.db")]) == 1
    assert "找不到來源" in capsys.readouterr().err
    assert not missing.exists() and not (tmp_path / "t.db").exists()
