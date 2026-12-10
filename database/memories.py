"""장기 기억 저장소 (FR-51, FR-52)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from database.db import Database, now_iso

Source = Literal["chat", "manual"]
MAX_CONTENT = 300


@dataclass(frozen=True)
class Memory:
    id: int
    content: str
    source: Source
    created_at: str
    updated_at: str
    last_used_at: str | None
    use_count: int


class MemoryNotFoundError(LookupError):
    pass


def clean_content(text: str) -> str:
    """공백 정리. 비었거나 너무 길면 ValueError."""
    one = " ".join(str(text).split())
    if not one:
        raise ValueError("기억할 내용이 비어 있어요.")
    if len(one) > MAX_CONTENT:
        raise ValueError(f"기억은 {MAX_CONTENT}자까지 저장할 수 있어요.")
    return one


class MemoryRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row(r) -> Memory:
        return Memory(r["id"], r["content"], r["source"], r["created_at"], r["updated_at"],
                      r["last_used_at"], r["use_count"])

    def add(self, content: str, source: Source = "manual") -> Memory:
        content = clean_content(content)
        now = now_iso()
        with self.db.transaction() as c:
            cur = c.execute("INSERT INTO memories (content, source, created_at, updated_at) VALUES (?, ?, ?, ?)",
                            (content, source, now, now))
            mid = cur.lastrowid
        return self.get(mid)

    def get(self, memory_id: int) -> Memory:
        rows = self.db.query("SELECT * FROM memories WHERE id = ?", (memory_id,))
        if not rows:
            raise MemoryNotFoundError(memory_id)
        return self._row(rows[0])

    def find_same(self, content: str) -> Memory | None:
        rows = self.db.query("SELECT * FROM memories WHERE content = ?", (" ".join(content.split()),))
        return self._row(rows[0]) if rows else None

    def update(self, memory_id: int, content: str) -> Memory:
        content = clean_content(content)
        with self.db.transaction() as c:
            cur = c.execute("UPDATE memories SET content = ?, updated_at = ? WHERE id = ?",
                            (content, now_iso(), memory_id))
            if cur.rowcount == 0:
                raise MemoryNotFoundError(memory_id)
        return self.get(memory_id)

    def delete(self, memory_id: int) -> None:
        with self.db.transaction() as c:
            if c.execute("DELETE FROM memories WHERE id = ?", (memory_id,)).rowcount == 0:
                raise MemoryNotFoundError(memory_id)

    def list(self, limit: int = 1000) -> list[Memory]:
        return [self._row(r) for r in
                self.db.query("SELECT * FROM memories ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,))]

    def count(self) -> int:
        return self.db.query("SELECT COUNT(*) FROM memories")[0][0]

    def mark_used(self, ids: list[int]) -> None:
        if not ids:
            return
        now = now_iso()
        with self.db.transaction() as c:
            c.executemany("UPDATE memories SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
                          [(now, i) for i in ids])
