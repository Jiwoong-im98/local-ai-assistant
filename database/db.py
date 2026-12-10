"""SQLite 연결과 마이그레이션 (TRD §4.1).

연결 하나를 잠금(RLock)으로 보호해 여러 스레드(콘솔 워커, 이후 GUI 워커)에서 쓴다.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{3})_[\w-]+\.sql$")


def now_iso() -> str:
    """로컬 시간 + UTC 오프셋 ISO8601 (초 단위)."""
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class DatabaseError(Exception):
    pass


class Database:
    def __init__(self, path: Path | str, migrations_dir: Path = MIGRATIONS_DIR) -> None:
        self.path = Path(path) if str(path) != ":memory:" else path
        self.migrations_dir = migrations_dir
        if isinstance(self.path, Path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5)
        except sqlite3.Error as e:
            raise DatabaseError(f"DB를 열 수 없습니다: {self.path} ({e})") from e
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")

    # ------------------------------------------------------------------ 연결

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """잠금 + 트랜잭션. 예외 시 롤백."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ 마이그레이션

    def schema_version(self) -> int:
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            row = self._conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
            return row[0] or 0

    def pending_migrations(self) -> list[tuple[int, Path]]:
        found = []
        for f in sorted(self.migrations_dir.glob("*.sql")):
            m = _MIGRATION_RE.match(f.name)
            if m:
                found.append((int(m.group(1)), f))
        current = self.schema_version()
        return [(v, f) for v, f in found if v > current]

    def migrate(self) -> list[int]:
        """적용 안 된 마이그레이션을 번호 순서대로 하나씩 트랜잭션으로 적용한다."""
        applied = []
        for version, path in self.pending_migrations():
            sql = path.read_text(encoding="utf-8")
            with self._lock:
                try:
                    # executescript는 자체 COMMIT을 하므로 BEGIN으로 감싸 원자성을 유지한다
                    self._conn.executescript(
                        f"BEGIN;\n{sql}\nINSERT INTO schema_version VALUES ({version}, '{now_iso()}');\nCOMMIT;")
                except sqlite3.Error as e:
                    self._conn.rollback()
                    raise DatabaseError(f"마이그레이션 {path.name} 실패: {e}") from e
            log.info("마이그레이션 적용: %s", path.name)
            applied.append(version)
        return applied


def open_database(path: Path | str) -> Database:
    """DB를 열고 마이그레이션까지 적용한다."""
    db = Database(path)
    db.migrate()
    return db
