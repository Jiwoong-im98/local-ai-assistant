"""내 문서 검색 색인 저장 (doc_files·doc_chunks). 벡터는 float32 바이트."""
from __future__ import annotations

from array import array
from dataclasses import dataclass

from database.db import Database, now_iso


@dataclass(frozen=True)
class StoredChunk:
    id: int
    path: str
    idx: int
    text: str
    vector: list[float] | None


class DocumentRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def files(self) -> dict[str, tuple[float, int, str, int]]:
        """path → (mtime, size, status, 조각 방식 버전)."""
        return {r["path"]: (r["mtime"], r["size"], r["status"], r["version"])
                for r in self.db.query("SELECT path, mtime, size, status, version FROM doc_files")}

    def replace_file(self, path: str, mtime: float, size: int, status: str,
                     chunks: list[tuple[str, list[float] | None]], model: str, version: int = 1) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM doc_chunks WHERE path = ?", (path,))
            c.execute("INSERT OR REPLACE INTO doc_files (path, mtime, size, n_chunks, status, indexed_at, version) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)", (path, mtime, size, len(chunks), status, now_iso(), version))
            c.executemany("INSERT INTO doc_chunks (path, idx, text, model, vector) VALUES (?, ?, ?, ?, ?)",
                          [(path, i, t, model if v is not None else "",
                            array("f", v).tobytes() if v is not None else None)
                           for i, (t, v) in enumerate(chunks)])

    def remove(self, paths: list[str]) -> None:
        if not paths:
            return
        with self.db.transaction() as c:
            c.executemany("DELETE FROM doc_chunks WHERE path = ?", [(p,) for p in paths])
            c.executemany("DELETE FROM doc_files WHERE path = ?", [(p,) for p in paths])

    def all_chunks(self, model: str) -> list[StoredChunk]:
        out = []
        for r in self.db.query("SELECT id, path, idx, text, model, vector FROM doc_chunks ORDER BY id"):
            vec = None
            if r["vector"] is not None and r["model"] == model:
                a = array("f")
                a.frombytes(r["vector"])
                vec = a.tolist()
            out.append(StoredChunk(r["id"], r["path"], r["idx"], r["text"], vec))
        return out

    def counts(self) -> tuple[int, int]:
        """(색인된 파일 수, 조각 수)."""
        f = self.db.query("SELECT COUNT(*) n FROM doc_files WHERE status = 'ok'")[0]["n"]
        c = self.db.query("SELECT COUNT(*) n FROM doc_chunks")[0]["n"]
        return f, c

    def pending_vectors(self, model: str, per_file: int, limit: int) -> list[tuple[int, str, str]]:
        """의미 벡터가 아직 없는(또는 다른 모델) 조각: 파일마다 앞 per_file개, 최근에 고친 파일부터. (id, path, text)."""
        rows = self.db.query(
            "SELECT c.id, c.path, c.text FROM doc_chunks c JOIN doc_files f ON f.path = c.path "
            "WHERE c.idx < ? AND (c.vector IS NULL OR c.model != ?) ORDER BY f.mtime DESC, c.path, c.idx LIMIT ?",
            (per_file, model, limit))
        return [(r["id"], r["path"], r["text"]) for r in rows]

    def set_vectors(self, model: str, items: list[tuple[int, list[float]]]) -> None:
        with self.db.transaction() as c:
            c.executemany("UPDATE doc_chunks SET model = ?, vector = ? WHERE id = ?",
                          [(model, array("f", v).tobytes(), i) for i, v in items])

    def vector_count(self, model: str) -> int:
        return self.db.query("SELECT COUNT(*) n FROM doc_chunks WHERE vector IS NOT NULL AND model = ?",
                             (model,))[0]["n"]

    def vector_chunks(self, model: str) -> list[StoredChunk]:
        """의미 벡터가 있는 조각만 (메모리에 올려 두는 것은 이것뿐)."""
        out = []
        for r in self.db.query("SELECT id, path, idx, text, vector FROM doc_chunks "
                               "WHERE vector IS NOT NULL AND model = ? ORDER BY id", (model,)):
            a = array("f")
            a.frombytes(r["vector"])
            out.append(StoredChunk(r["id"], r["path"], r["idx"], r["text"], a.tolist()))
        return out

    def keyword_chunks(self, word: str, limit: int = 500) -> list[StoredChunk]:
        """글자나 파일 경로에 word가 들어간 조각 (대소문자 무시). 메모리에 전부 올리지 않고 DB에서 찾는다."""
        w = word.lower()
        rows = self.db.query("SELECT id, path, idx, text FROM doc_chunks "
                             "WHERE instr(lower(text), ?) > 0 OR instr(lower(path), ?) > 0 LIMIT ?", (w, w, limit))
        return [StoredChunk(r["id"], r["path"], r["idx"], r["text"], None) for r in rows]
