"""대화 저장소 (TRD §4.3)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from database.db import Database, now_iso

Status = Literal["ok", "cancelled", "error"]
InputMode = Literal["text", "voice"]
TITLE_MAX = 30


@dataclass(frozen=True)
class ConversationSummary:
    id: int
    title: str
    created_at: str
    updated_at: str
    model: str | None
    message_count: int


@dataclass(frozen=True)
class StoredMessage:
    id: int
    conversation_id: int
    role: str
    content: str
    status: Status
    input_mode: InputMode
    created_at: str
    tokens_in: int | None = None
    tokens_out: int | None = None
    latency_ms: int | None = None


@dataclass(frozen=True)
class NewMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    status: Status = "ok"
    input_mode: InputMode = "text"
    tokens_in: int | None = None
    tokens_out: int | None = None
    latency_ms: int | None = None


def make_title(text: str) -> str:
    """첫 사용자 메시지로 제목을 만든다 (공백 정리, 30자)."""
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= TITLE_MAX else one_line[:TITLE_MAX - 1] + "…"


class ConversationNotFoundError(LookupError):
    pass


class ConversationRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, model: str | None = None, title: str = "새 대화") -> int:
        ts = now_iso()
        with self.db.transaction() as c:
            cur = c.execute(
                "INSERT INTO conversations (title, created_at, updated_at, model) VALUES (?, ?, ?, ?)",
                (title, ts, ts, model))
            return int(cur.lastrowid)

    def get(self, conversation_id: int) -> ConversationSummary:
        rows = self.db.query(_SUMMARY_SQL + " WHERE c.id = ? GROUP BY c.id", (conversation_id,))
        if not rows:
            raise ConversationNotFoundError(conversation_id)
        return _summary(rows[0])

    def list(self, limit: int = 50) -> list[ConversationSummary]:
        rows = self.db.query(_SUMMARY_SQL + " GROUP BY c.id ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
                             (limit,))
        return [_summary(r) for r in rows]

    def get_messages(self, conversation_id: int) -> list[StoredMessage]:
        self.get(conversation_id)  # 없으면 ConversationNotFoundError
        rows = self.db.query("SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,))
        return [StoredMessage(**dict(r)) for r in rows]

    def add_message(self, conversation_id: int, msg: NewMessage, model: str | None = None) -> int:
        """메시지를 추가하고 대화의 updated_at(과 model)을 갱신한다."""
        ts = now_iso()
        with self.db.transaction() as c:
            if c.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
                raise ConversationNotFoundError(conversation_id)
            cur = c.execute(
                "INSERT INTO messages (conversation_id, role, content, status, input_mode, created_at, "
                "tokens_in, tokens_out, latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (conversation_id, msg.role, msg.content, msg.status, msg.input_mode, ts,
                 msg.tokens_in, msg.tokens_out, msg.latency_ms))
            c.execute("UPDATE conversations SET updated_at = ?, model = COALESCE(?, model) WHERE id = ?",
                      (ts, model, conversation_id))
            return int(cur.lastrowid)

    def rename(self, conversation_id: int, title: str) -> None:
        with self.db.transaction() as c:
            if c.execute("UPDATE conversations SET title = ? WHERE id = ?",
                         (title, conversation_id)).rowcount == 0:
                raise ConversationNotFoundError(conversation_id)

    def delete(self, conversation_id: int) -> None:
        with self.db.transaction() as c:
            if c.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,)).rowcount == 0:
                raise ConversationNotFoundError(conversation_id)


_SUMMARY_SQL = (
    "SELECT c.id, c.title, c.created_at, c.updated_at, c.model, COUNT(m.id) AS message_count "
    "FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id AND m.role IN ('user', 'assistant')")


def _summary(row) -> ConversationSummary:
    return ConversationSummary(**dict(row))
