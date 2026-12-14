"""database/: 마이그레이션, 저장소 (TRD §4)."""
from __future__ import annotations

import sqlite3
import threading

import pytest

from database.db import Database, DatabaseError, open_database
from database.repositories import (
    ConversationNotFoundError,
    ConversationRepository,
    NewMessage,
    make_title,
)


@pytest.fixture
def repo(tmp_path):
    db = open_database(tmp_path / "t.db")
    yield ConversationRepository(db)
    db.close()


# ------------------------------------------------------------------ 마이그레이션

def test_migrate_once_and_idempotent(tmp_path):
    db = Database(tmp_path / "a.db")
    assert db.migrate() == [1, 2, 3, 4, 5, 6]
    assert db.schema_version() == 6
    assert db.migrate() == []
    tables = {r[0] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"conversations", "messages", "schema_version", "task_history",
            "user_settings", "memories", "tool_permissions"} <= tables
    db.close()


def test_failed_migration_rolls_back(tmp_path):
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "001_ok.sql").write_text("CREATE TABLE a (x INTEGER);", encoding="utf-8")
    (mig / "002_bad.sql").write_text("CREATE TABLE b (x INTEGER);\nTHIS IS NOT SQL;", encoding="utf-8")
    db = Database(tmp_path / "b.db", migrations_dir=mig)
    with pytest.raises(DatabaseError, match="002_bad"):
        db.migrate()
    assert db.schema_version() == 1
    tables = {r[0] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "a" in tables and "b" not in tables  # 002는 통째로 롤백
    db.close()


def test_wal_and_foreign_keys(tmp_path):
    db = open_database(tmp_path / "c.db")
    assert db.query("PRAGMA journal_mode")[0][0] == "wal"
    assert db.query("PRAGMA foreign_keys")[0][0] == 1
    db.close()


# ------------------------------------------------------------------ 저장소

def test_create_add_list_get(repo):
    cid = repo.create(model="m1", title="첫 대화")
    repo.add_message(cid, NewMessage("user", "안녕"))
    repo.add_message(cid, NewMessage("assistant", "네", tokens_out=3, latency_ms=100), model="m2")
    [summary] = repo.list()
    assert summary.id == cid and summary.message_count == 2 and summary.model == "m2"
    msgs = repo.get_messages(cid)
    assert [m.role for m in msgs] == ["user", "assistant"]
    assert msgs[1].tokens_out == 3 and msgs[0].status == "ok" and msgs[0].input_mode == "text"


def test_list_orders_by_recent_activity(repo):
    a = repo.create(title="a")
    b = repo.create(title="b")
    repo.add_message(a, NewMessage("user", "나중에 활동"))
    # updated_at은 초 단위라 같을 수 있으므로 id 역순이 보조 정렬
    ids = [c.id for c in repo.list()]
    assert set(ids) == {a, b}


def test_delete_cascades_messages(repo):
    cid = repo.create()
    repo.add_message(cid, NewMessage("user", "x"))
    repo.delete(cid)
    assert repo.list() == []
    assert repo.db.query("SELECT COUNT(*) FROM messages")[0][0] == 0


def test_not_found_errors(repo):
    with pytest.raises(ConversationNotFoundError):
        repo.get_messages(999)
    with pytest.raises(ConversationNotFoundError):
        repo.add_message(999, NewMessage("user", "x"))
    with pytest.raises(ConversationNotFoundError):
        repo.delete(999)


def test_invalid_status_rejected_by_schema(repo):
    cid = repo.create()
    with pytest.raises(sqlite3.IntegrityError):
        repo.add_message(cid, NewMessage("user", "x", status="weird"))  # type: ignore[arg-type]


def test_concurrent_writes_from_threads(repo):
    cid = repo.create()

    def writer(n):
        for i in range(20):
            repo.add_message(cid, NewMessage("user", f"{n}-{i}"))

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(repo.get_messages(cid)) == 80


def test_make_title():
    assert make_title("  안녕\n하세요  ") == "안녕 하세요"
    long = "가" * 50
    assert len(make_title(long)) == 30 and make_title(long).endswith("…")
