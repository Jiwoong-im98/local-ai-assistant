"""LLM ↔ Tool 루프 (spec §5.3, §6.1). Ollama 기본 tool calling 사용 (tool-design.md 실측).

1. tools 스키마와 함께 LLM 호출
2. tool_calls가 있으면 순서대로 ToolRouter로 처리하고 결과를 role=tool 메시지로 붙인다
3. tool_calls가 없을 때까지 반복 (최대 max_rounds). 한도에 닿으면 도구 없이 마지막 설명을 받는다.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Callable

from agent.schemas import Outcome, ToolOutcome
from agent.tool_registry import ToolRegistry
from agent.tool_router import ToolRouter
from llm.ollama_client import ChatMessage, ChatResult, ToolCall

log = logging.getLogger(__name__)


@dataclass
class AgentResult:
    result: ChatResult
    outcomes: list[ToolOutcome] = field(default_factory=list)
    rounds: int = 0


def _call_key(name: str, args) -> str:
    try:
        return name + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return name + str(args)


class Agent:
    def __init__(self, client, registry: ToolRegistry, router: ToolRouter, *, max_rounds: int = 4,
                 max_invalid_retries: int = 1,
                 intent_fallback: Callable[[str], tuple[str, dict] | None] | None = None,
                 tool_selector: Callable[[str, list[ChatMessage]], set[str] | None] | None = None) -> None:
        """intent_fallback(사용자 문장) → (도구, 인자) | None.

        모델이 첫 응답에서 도구를 고르지 않았을 때만 쓰는 보조 규칙 (예: '○○ 틀어줘' → 음악 도구).
        규칙이 맞는 문장이면 첫 응답 글자를 바로 보여 주지 않고 모아 두었다가, 모델이 도구를 안 고르면 버린다.
        보조 규칙의 호출도 똑같이 ToolRouter(검증·권한·승인)를 거친다.
        """
        self.intent_fallback = intent_fallback
        self.tool_selector = tool_selector   # (사용자 말, 이전 대화) → 보낼 도구 이름 | None(전체). agent/tool_selector.py
        self.client = client
        self.registry = registry
        self.router = router
        self.max_rounds = max_rounds
        self.max_invalid_retries = max_invalid_retries

    def run(self, messages: list[ChatMessage], *, on_token: Callable[[str], None] | None = None,
            on_thinking: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
            on_tool: Callable[[ToolOutcome], None] | None = None) -> AgentResult:
        msgs = list(messages)
        outcomes: list[ToolOutcome] = []
        seen: set[str] = set()
        invalid = 0
        tools = self.registry.ollama_tools() or None
        user_text = next((m.content for m in reversed(msgs) if m.role == "user"), "")
        fallback = None
        if self.intent_fallback is not None and tools:
            try:
                fallback = self.intent_fallback(user_text)
            except Exception:  # noqa: BLE001 - 보조 규칙 오류가 대화를 막지 않게
                log.exception("보조 규칙 오류")
            if fallback is not None and fallback[0] not in self.registry.names():
                fallback = None
        if self.tool_selector is not None and tools:
            try:
                chosen = self.tool_selector(user_text, msgs[:-1])
            except Exception:  # noqa: BLE001
                log.exception("도구 고르기 오류 — 전체 도구 사용")
                chosen = None
            if chosen is not None:
                if fallback is not None:
                    chosen = set(chosen) | {fallback[0]}      # 보조 규칙의 도구는 꼭 보이게
                picked = [t for t in tools if t["function"]["name"] in chosen]
                if picked:
                    log.info("도구 %d/%d개만 보냄", len(picked), len(tools))
                    tools = picked
        rounds = 0
        while True:
            rounds += 1
            use_tools = tools if rounds <= self.max_rounds else None  # 한도 초과 → 설명만
            held: list[str] | None = [] if (rounds == 1 and fallback is not None) else None
            result = self.client.chat(msgs, on_token=held.append if held is not None else on_token,
                                      on_thinking=on_thinking, cancel=cancel, tools=use_tools)
            if held is not None:
                if not result.cancelled and not result.tool_calls:
                    log.info("모델이 도구를 고르지 않아 보조 규칙으로 %s 호출", fallback[0])
                    result.tool_calls = [ToolCall(fallback[0], dict(fallback[1]))]
                    result.text = ""
                elif on_token is not None:
                    for t in held:
                        on_token(t)
            if result.cancelled or not result.tool_calls or use_tools is None:
                if result.tool_calls and use_tools is None:
                    log.warning("도구 없이 요청했는데 tool_calls가 왔습니다 — 무시")
                    result.tool_calls = []
                return AgentResult(result, outcomes, rounds)

            msgs.append(ChatMessage("assistant", result.text, tool_calls=result.tool_calls))
            stop_tools = False
            skip_reason = ""
            for call in result.tool_calls:
                key = _call_key(call.name, call.arguments)
                if skip_reason:
                    out = self.router.skip(call.name, call.arguments, skip_reason)
                elif key in seen:
                    # 같은 호출 반복 → 다시 실행하지 않고 도구 사용을 끝낸다 (무한 반복 방지)
                    out = self.router.skip(call.name, call.arguments, "같은 요청이 반복되어 다시 실행하지 않았어요.")
                    stop_tools = True
                else:
                    seen.add(key)
                    out = self.router.execute(call.name, call.arguments, cancel)
                outcomes.append(out)
                if on_tool is not None:
                    on_tool(out)
                msgs.append(ChatMessage("tool", out.to_llm_content(), tool_name=call.name))
                if out.outcome is Outcome.INVALID_ARGS:
                    invalid += 1
                if out.outcome in (Outcome.DENIED, Outcome.CANCELLED) and not skip_reason:
                    # 거부·중단 뒤의 작업은 실행하지 않는다 (순차 작업의 앞 단계가 막힘)
                    stop_tools = True
                    skip_reason = "앞 작업이 실행되지 않아 이어서 실행하지 않았어요."
            if cancel is not None and cancel.is_set():
                return AgentResult(ChatResult(text="", cancelled=True), outcomes, rounds)
            if stop_tools or invalid > self.max_invalid_retries:
                tools = None  # 다음 호출은 도구 없이 결과만 설명
