"""Tool 호출 이력 저장 (FR-27)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from database.db import Database, now_iso

_MAX_ARGS_JSON = 2000
_REDACT_KEYS = ("password", "passwd", "token", "secret", "api_key", "apikey")


def _args_json(args: Any) -> str:
    """인자를 JSON으로. 비밀처럼 보이는 키는 가리고, 너무 길면 자른다 (규칙 8)."""
    if isinstance(args, dict):
        args = {k: ("***" if any(r in str(k).lower() for r in _REDACT_KEYS) else v) for k, v in args.items()}
    try:
        text = json.dumps(args, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = json.dumps(str(args), ensure_ascii=False)
    return text if len(text) <= _MAX_ARGS_JSON else text[:_MAX_ARGS_JSON] + "…"


@dataclass
class TaskRecord:
    id: int
    conversation_id: int | None
    tool_name: str
    args_json: str
    risk: str | None
    approved: int | None
    outcome: str
    ok: int
    verified: int
    message: str
    started_at: str
    duration_ms: int | None


class TaskHistoryRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add(self, *, tool_name: str, args: Any, outcome: str, ok: bool, verified: bool, message: str,
            risk: str | None = None, approved: bool | None = None, conversation_id: int | None = None,
            duration_ms: float | None = None, started_at: str | None = None) -> int:
        with self.db.transaction() as c:
            cur = c.execute(
                "INSERT INTO task_history (conversation_id, tool_name, args_json, risk, approved, outcome, ok, "
                "verified, message, started_at, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (conversation_id, tool_name[:100], _args_json(args), risk,
                 None if approved is None else int(approved), outcome, int(ok), int(verified),
                 message[:1000], started_at or now_iso(), None if duration_ms is None else int(duration_ms)))
            return int(cur.lastrowid)

    def recent(self, limit: int = 20, conversation_id: int | None = None) -> list[TaskRecord]:
        if conversation_id is None:
            rows = self.db.query("SELECT * FROM task_history ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self.db.query("SELECT * FROM task_history WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
                                 (conversation_id, limit))
        return [TaskRecord(**dict(r)) for r in rows]
