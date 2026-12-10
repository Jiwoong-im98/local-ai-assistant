"""UI가 쓰는 유일한 창구 (TRD §1.1, §4.3).

콘솔·GUI는 Assistant의 공개 메서드만 부른다. LLM·DB를 직접 다루지 않는다.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from database.repositories import ConversationRepository, ConversationSummary, InputMode, StoredMessage
from llm.errors import AssistantError
from llm.ollama_client import ChatResult, OllamaClient
from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT, build_messages
from memory.conversation import ConversationManager, estimate_tokens

log = logging.getLogger(__name__)


class Assistant:
    def __init__(self, client: OllamaClient, repo: ConversationRepository, *, max_turns: int,
                 num_ctx: int, system_prompt: str = DEFAULT_SYSTEM_PROMPT) -> None:
        self.client = client
        self.repo = repo
        self.system_prompt = system_prompt
        self.conversation = ConversationManager(repo, max_turns=max_turns, num_ctx=num_ctx)
        self._busy = threading.Lock()

    # ------------------------------------------------------------------ 대화

    def send_text(self, text: str, *, on_token: Callable[[str], None] | None = None,
                  on_thinking: Callable[[str], None] | None = None,
                  cancel: threading.Event | None = None, input_mode: InputMode = "text") -> ChatResult:
        """사용자 입력을 기록하고 응답을 생성·기록한다.

        - 취소: 부분 응답을 status='cancelled'로 저장하고 cancelled=True 결과를 돌려준다.
        - LLM 오류: 사용자 안내 문구를 status='error'로 저장하고 예외를 다시 올린다.
        - 동시에 두 요청이 들어오면 두 번째는 RuntimeError (중복 요청 방지, spec §10).
        """
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("이전 요청을 처리하는 중입니다")
        try:
            reserve = estimate_tokens(self.system_prompt) + estimate_tokens(text)
            history = self.conversation.context_messages(reserve_tokens=reserve)
            messages = build_messages(history, text, max_turns=len(history) // 2 + 1,
                                      system_prompt=self.system_prompt)
            model = self.client.model
            self.conversation.record_user(text, input_mode, model=model)
            try:
                result = self.client.chat(messages, on_token=on_token, on_thinking=on_thinking,
                                          cancel=cancel)
            except AssistantError as e:
                self.conversation.record_assistant(e.user_message, "error", model=model)
                raise
            st = result.stats
            self.conversation.record_assistant(
                result.text, "cancelled" if result.cancelled else "ok", model=model,
                tokens_in=st.prompt_tokens if st else None, tokens_out=st.output_tokens if st else None,
                latency_ms=int(st.wall_ms) if st else None)
            return result
        finally:
            self._busy.release()

    # ------------------------------------------------------------------ 대화 목록

    @property
    def current_conversation_id(self) -> int | None:
        return self.conversation.current_id

    def new_conversation(self) -> None:
        self.conversation.start_new()

    def list_conversations(self, limit: int = 50) -> list[ConversationSummary]:
        return self.repo.list(limit)

    def open_conversation(self, conversation_id: int) -> list[StoredMessage]:
        return self.conversation.load(conversation_id)

    def delete_conversation(self, conversation_id: int) -> None:
        self.repo.delete(conversation_id)
        if self.conversation.current_id == conversation_id:
            self.conversation.start_new()
