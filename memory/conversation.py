"""현재 대화 상태와 프롬프트 문맥 구성 (TRD §4.3, §3.3)."""
from __future__ import annotations

from database.db import now_iso
from database.repositories import (
    ConversationRepository,
    InputMode,
    NewMessage,
    Status,
    StoredMessage,
    make_title,
)
from llm.ollama_client import ChatMessage

CHARS_PER_TOKEN = 2.0  # 한국어 대략치 (TRD §3.3 제안). 과소 추정보다 과대 추정이 안전.


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 4  # +4: 역할 표시 등 메시지 오버헤드


def complete_turns(messages: list[StoredMessage]) -> list[list[StoredMessage]]:
    """user 메시지와 그 뒤 assistant 응답(status=ok)이 짝을 이룬 턴만 돌려준다.

    응답이 취소·오류였거나 아직 없는 user 메시지는 문맥에서 뺀다.
    """
    turns: list[list[StoredMessage]] = []
    pending: StoredMessage | None = None
    for m in messages:
        if m.role == "user":
            pending = m
        elif m.role == "assistant" and pending is not None:
            if m.status == "ok":
                turns.append([pending, m])
            pending = None
    return turns


class ConversationManager:
    """지금 이어가는 대화 하나를 관리한다.

    대화는 첫 사용자 메시지를 기록할 때 DB에 만든다 (빈 대화가 목록에 쌓이지 않도록).
    """

    def __init__(self, repo: ConversationRepository, *, max_turns: int, num_ctx: int,
                 context_ratio: float = 0.7) -> None:
        self.repo = repo
        self.max_turns = max_turns
        self.token_budget = int(num_ctx * context_ratio)
        self.current_id: int | None = None
        self._messages: list[StoredMessage] = []

    # ------------------------------------------------------------------ 대화 선택

    def start_new(self) -> None:
        self.current_id = None
        self._messages = []

    def load(self, conversation_id: int) -> list[StoredMessage]:
        """기존 대화를 불러와 이어간다. 없으면 ConversationNotFoundError."""
        msgs = self.repo.get_messages(conversation_id)
        self.current_id = conversation_id
        self._messages = msgs
        return list(msgs)

    @property
    def messages(self) -> list[StoredMessage]:
        return list(self._messages)

    # ------------------------------------------------------------------ 문맥

    def context_messages(self, reserve_tokens: int = 0) -> list[ChatMessage]:
        """최근 완결된 턴을 max_turns - 1개까지, 토큰 예산 안에서 돌려준다.

        reserve_tokens: 시스템 프롬프트와 새 입력에 쓸 토큰 (예산에서 뺀다).
        새 입력도 1턴이므로 이전 턴은 max_turns - 1개까지.
        """
        turns = complete_turns(self._messages)[-max(self.max_turns - 1, 0):] if self.max_turns > 1 else []
        budget = self.token_budget - reserve_tokens
        kept: list[list[StoredMessage]] = []
        for turn in reversed(turns):
            cost = sum(estimate_tokens(m.content) for m in turn)
            if cost > budget:
                break
            budget -= cost
            kept.append(turn)
        kept.reverse()
        return [ChatMessage(m.role, m.content) for turn in kept for m in turn]  # type: ignore[arg-type]

    # ------------------------------------------------------------------ 기록

    def record_user(self, text: str, mode: InputMode = "text", model: str | None = None) -> StoredMessage:
        if self.current_id is None:
            self.current_id = self.repo.create(model=model, title=make_title(text))
        return self._record(NewMessage("user", text, input_mode=mode), model)

    def record_assistant(self, text: str, status: Status = "ok", *, model: str | None = None,
                         tokens_in: int | None = None, tokens_out: int | None = None,
                         latency_ms: int | None = None) -> StoredMessage:
        if self.current_id is None:
            raise RuntimeError("record_user 전에 record_assistant를 호출했습니다")
        return self._record(NewMessage("assistant", text, status=status, tokens_in=tokens_in,
                                       tokens_out=tokens_out, latency_ms=latency_ms), model)

    def _record(self, msg: NewMessage, model: str | None) -> StoredMessage:
        assert self.current_id is not None
        msg_id = self.repo.add_message(self.current_id, msg, model=model)
        # 방금 쓴 행을 다시 읽지 않고 메모리에 반영 (created_at은 DB 값과 초 단위로 같다)
        stored = StoredMessage(id=msg_id, conversation_id=self.current_id, role=msg.role,
                               content=msg.content, status=msg.status, input_mode=msg.input_mode,
                               created_at=now_iso(), tokens_in=msg.tokens_in,
                               tokens_out=msg.tokens_out, latency_ms=msg.latency_ms)
        self._messages.append(stored)
        return stored
