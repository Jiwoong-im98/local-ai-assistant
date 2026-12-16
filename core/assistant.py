"""UI가 쓰는 유일한 창구 (TRD §1.1, §4.3).

콘솔·GUI는 Assistant의 공개 메서드만 부른다. LLM·DB를 직접 다루지 않는다.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import TYPE_CHECKING, Callable

from database.repositories import ConversationRepository, ConversationSummary, InputMode, StoredMessage
from llm.errors import AssistantError
from llm.ollama_client import ChatResult, OllamaClient
from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT, TOOL_RULES, build_messages, today_note
from memory.conversation import ConversationManager, estimate_tokens

if TYPE_CHECKING:
    from agent.agent import Agent
    from agent.schemas import ToolOutcome
    from database.settings import SettingsRepository, ToolPermissionRepository
    from memory.memory_manager import MemoryManager

log = logging.getLogger(__name__)
_URL = r"(?:https?://|www\.)[^\s)\]>\"'<\\]+"


class Assistant:
    def __init__(self, client: OllamaClient, repo: ConversationRepository, *, max_turns: int,
                 num_ctx: int, system_prompt: str = DEFAULT_SYSTEM_PROMPT, agent: "Agent | None" = None,
                 memory: "MemoryManager | None" = None, settings: "SettingsRepository | None" = None,
                 tool_permissions: "ToolPermissionRepository | None" = None) -> None:
        self.client = client
        self.repo = repo
        self.memory = memory                    # Phase 7: 장기 기억 (없으면 기억 기능 꺼짐)
        self.settings = settings                # Phase 7: 재시작 후 복원할 설정
        self.tool_permissions = tool_permissions
        self.base_system_prompt = system_prompt
        self.agent = agent
        self.conversation = ConversationManager(repo, max_turns=max_turns, num_ctx=num_ctx)
        self.last_tool_outcomes: list[ToolOutcome] = []
        # 모든 턴(텍스트·음성)의 Tool 결과를 받는 구독자 (GUI 작업 표시용)
        self.tool_listeners: list[Callable[[ToolOutcome], None]] = []
        self.timers = None
        self.documents = None          # 내 문서 검색 색인 (memory.doc_index.DocIndex)   # tools.desktop.TimerManager (앱이 넣어 줌, 화면·콘솔이 알림을 받음)
        self._busy = threading.Lock()

    @property
    def tools_enabled(self) -> bool:
        return self.agent is not None and len(self.agent.registry) > 0

    @property
    def system_prompt(self) -> str:
        if not self.tools_enabled:
            return self.base_system_prompt + today_note()
        rules = TOOL_RULES
        if "remember" in self.agent.registry.names():  # type: ignore[union-attr]
            from memory.memory_manager import REMEMBER_RULE
            rules += REMEMBER_RULE
        return self.base_system_prompt + rules + today_note()

    # ------------------------------------------------------------------ 대화

    def send_text(self, text: str, *, on_token: Callable[[str], None] | None = None,
                  on_thinking: Callable[[str], None] | None = None,
                  cancel: threading.Event | None = None, input_mode: InputMode = "text",
                  on_tool: "Callable[[ToolOutcome], None] | None" = None) -> ChatResult:
        """사용자 입력을 기록하고 응답을 생성·기록한다.

        - Agent가 있으면 Tool 호출 루프를 거친다. 호출 결과는 last_tool_outcomes와 on_tool로 알린다.
          (Tool 호출 상세는 task_history에 남고, messages에는 사용자 입력과 최종 답만 저장한다.)

        - 취소: 부분 응답을 status='cancelled'로 저장하고 cancelled=True 결과를 돌려준다.
        - LLM 오류: 사용자 안내 문구를 status='error'로 저장하고 예외를 다시 올린다.
        - 동시에 두 요청이 들어오면 두 번째는 RuntimeError (중복 요청 방지, spec §10).
        """
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("이전 요청을 처리하는 중입니다")
        self.last_tool_outcomes = []
        t0, status = time.perf_counter(), "error"
        try:
            system_prompt = self.system_prompt
            # 관련 기억만 골라 이번 말 뒤에 참고로 붙인다 (FR-53). LLM 요청에만 쓰고 DB에는 원래 말을 저장
            note = self.memory.begin_turn(text) if self.memory is not None else ""
            from tools import web_info
            web_info.set_turn_text(text)          # 뉴스 링크는 사용자가 달라고 할 때만
            reserve = estimate_tokens(system_prompt) + estimate_tokens(text + note)
            history = self.conversation.context_messages(reserve_tokens=reserve)
            messages = build_messages(history, text + note, max_turns=len(history) // 2 + 1,
                                      system_prompt=system_prompt)
            model = self.client.model
            self.conversation.record_user(text, input_mode, model=model)
            try:
                if self.tools_enabled:
                    run = self.agent.run(messages, on_token=on_token, on_thinking=on_thinking,  # type: ignore[union-attr]
                                         cancel=cancel, on_tool=self._collect(on_tool))
                    result = run.result
                else:
                    result = self.client.chat(messages, on_token=on_token, on_thinking=on_thinking,
                                              cancel=cancel)
            except AssistantError as e:
                self._record_tools(model)
                self.conversation.record_assistant(e.user_message, "error", model=model)
                raise
            self._record_tools(model)
            result.text = self._drop_unseen_links(result.text, text, history)
            st = result.stats
            self.conversation.record_assistant(
                result.text, "cancelled" if result.cancelled else "ok", model=model,
                tokens_in=st.prompt_tokens if st else None, tokens_out=st.output_tokens if st else None,
                latency_ms=int(st.wall_ms) if st else None)
            status = "cancelled" if result.cancelled else "ok"
            return result
        finally:
            # 실사용 점검용 (_tools/usage_check.py): 숫자만 남기고 말·답 내용은 남기지 않는다
            log.info("턴 끝: %s %s %.2fs 도구 %d개", input_mode, status, time.perf_counter() - t0,
                     len(self.last_tool_outcomes))
            self._busy.release()

    def _drop_unseen_links(self, answer: str, user_text: str, history: list) -> str:
        """답에 든 링크가 이번 대화의 도구 결과·사용자 말에 그대로 있는지 확인하고, 없는 링크는 지운다.

        실사용(12-15): 모델이 기사 주소를 지어냄 (yna.co.kr/view/?A=… → 열면 '정상적인 요청이 아님').
        프롬프트 규칙만으로는 32개 중 2개가 지어낸 주소였다 → 코드로 막는다.
        """
        if "http" not in answer and "www." not in answer:
            return answer
        seen = " ".join([user_text, *(o.to_llm_content() for o in self.last_tool_outcomes),
                         *(m.content for m in history if m.role in ("tool", "user"))])
        # 주소 단위로 정확히 같아야 한다 (앞부분만 같은 잘린 주소도 열리지 않으므로 지운다)
        seen = {u.rstrip(".,;:!?") for u in re.findall(_URL, seen.replace("\\/", "/"))}
        dropped = 0

        def md_link(m: re.Match) -> str:           # [제목](주소)
            nonlocal dropped
            if m.group(2) in seen:
                return m.group(0)
            dropped += 1
            return m.group(1) + " (링크 확인 안 됨)"

        def bare(m: re.Match) -> str:              # 주소만
            nonlocal dropped
            url = m.group(0).rstrip(".,;:!?")
            if url in seen:
                return m.group(0)
            dropped += 1
            return "(링크 확인 안 됨)" + m.group(0)[len(url):]
        out = re.sub(r"\[([^\]]*)\]\(((?:https?://|www\.)[^)\s]+)\)", md_link, answer)
        # 주소 중간의 'www.'를 새 주소로 보지 않게 (12-16: '(https://www.…)'가 'https://(링크 확인 안 됨)'으로 반쪽만 지워짐)
        out = re.sub(r"(?<![\w/.:\-])" + _URL, bare, out)
        if dropped:
            log.info("확인 안 된 링크 %d개를 답에서 지움", dropped)
            out += "\n\n(검색 결과에 없는 링크는 지웠어요. 기사 링크가 필요하면 '○○ 뉴스 링크 알려줘'라고 해 주세요.)"
        return out

    def _record_tools(self, model: str | None) -> None:
        """이번 턴에 처리한 도구 호출을 대화 기록에 남긴다 (다음 턴 문맥에 들어감)."""
        from memory.conversation import tool_record
        for out in self.last_tool_outcomes:
            self.conversation.record_tool(tool_record(out.tool_name, out.args or out.raw_args, out.to_llm_content()),
                                          model=model)

    def _collect(self, on_tool):
        def cb(out) -> None:
            self.last_tool_outcomes.append(out)
            for listener in [*self.tool_listeners, *([on_tool] if on_tool else [])]:
                try:
                    listener(out)
                except Exception:  # noqa: BLE001 - 표시 오류가 작업을 막지 않게
                    log.exception("tool listener 오류")
        return cb

    @property
    def last_used_memories(self) -> list:
        return list(self.memory.last_used) if self.memory is not None else []

    # ------------------------------------------------------------------ 도구별 제한 (줄이는 방향만)

    def tool_restrictions(self) -> list[dict]:
        """권한 단계로 등록된 도구 목록과 사용자 제한 상태 (설정 화면용)."""
        if self.agent is None:
            return []
        reg, perms = self.agent.registry, self.agent.router.permissions
        saved = self.tool_permissions.all() if self.tool_permissions else {}
        out = []
        for name in reg.all_names():
            spec = reg.spec(name)
            p = saved.get(name)
            out.append({"name": name, "description": spec.description, "risk": spec.risk.value,
                        "enabled": name in reg.names(),
                        "always_ask": perms.effective_risk(name, spec.risk).needs_approval,
                        "ask_fixed": spec.risk.needs_approval,
                        "saved": p is not None})
        return out

    def restrict_tool(self, name: str, *, enabled: bool, always_ask: bool) -> None:
        """도구 끄기/켜기, 항상 승인 받기. 권한 단계 밖 도구는 등록돼 있지 않아 켤 수 없다."""
        from agent.schemas import RiskLevel
        if self.agent is None:
            return
        reg, perms = self.agent.registry, self.agent.router.permissions
        spec = reg.spec(name)  # 미등록이면 KeyError
        reg.set_enabled(name, enabled)
        if always_ask and not spec.risk.needs_approval:
            perms.risk_overrides[name] = RiskLevel.MEDIUM
        else:
            perms.risk_overrides.pop(name, None)
        if self.tool_permissions is not None:
            self.tool_permissions.set(name, enabled=enabled,
                                      always_ask=always_ask and not spec.risk.needs_approval)

    def apply_saved_tool_restrictions(self) -> None:
        if self.agent is None or self.tool_permissions is None:
            return
        reg = self.agent.registry
        for name, p in self.tool_permissions.all().items():
            if name in reg.all_names():
                self.restrict_tool(name, enabled=p.enabled, always_ask=p.always_ask)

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
