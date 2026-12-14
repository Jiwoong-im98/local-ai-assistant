"""기억 임베딩 벡터 캐시 (memory_vectors 테이블). 벡터는 float32 바이트로 저장한다."""
from __future__ import annotations

import hashlib
from array import array

from database.db import Database


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


class MemoryVectorRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self, model: str) -> dict[int, tuple[str, list[float]]]:
        rows = self.db.query("SELECT memory_id, content_hash, vector FROM memory_vectors WHERE model = ?", (model,))
        out = {}
        for r in rows:
            v = array("f")
            v.frombytes(r["vector"])
            out[r["memory_id"]] = (r["content_hash"], v.tolist())
        return out

    def save(self, model: str, items: list[tuple[int, str, list[float]]]) -> None:
        with self.db.transaction() as c:
            c.executemany("INSERT OR REPLACE INTO memory_vectors (memory_id, model, content_hash, vector) "
                          "VALUES (?, ?, ?, ?)",
                          [(mid, model, h, array("f", vec).tobytes()) for mid, h, vec in items])

    def prune(self, keep_ids: set[int]) -> int:
        rows = self.db.query("SELECT memory_id FROM memory_vectors")
        gone = [r["memory_id"] for r in rows if r["memory_id"] not in keep_ids]
        if gone:
            with self.db.transaction() as c:
                c.executemany("DELETE FROM memory_vectors WHERE memory_id = ?", [(i,) for i in gone])
        return len(gone)
