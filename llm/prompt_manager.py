"""시스템 프롬프트와 대화 문맥 구성 (TRD §3.3)."""
from __future__ import annotations

from llm.ollama_client import ChatMessage

DEFAULT_SYSTEM_PROMPT = (
    "당신은 사용자의 PC에서 동작하는 한국어 개인 비서입니다. "
    "항상 한국어 존댓말로 짧고 정확하게 답합니다. "
    "모르는 것은 모른다고 말하고, 지어내지 않습니다."
)


def trim_history(history: list[ChatMessage], max_turns: int) -> list[ChatMessage]:
    """최근 max_turns턴만 남긴다. 1턴 = user 메시지 하나와 그 뒤의 응답들.

    잘린 결과가 assistant 메시지로 시작하지 않도록 user 메시지 경계에서 자른다.
    """
    if max_turns <= 0:
        return []
    user_idx = [i for i, m in enumerate(history) if m.role == "user"]
    if len(user_idx) <= max_turns:
        return [m for m in history if m.role != "system"]
    start = user_idx[-max_turns]
    return [m for m in history[start:] if m.role != "system"]


def build_messages(history: list[ChatMessage], user_text: str, *, max_turns: int,
                   system_prompt: str = DEFAULT_SYSTEM_PROMPT) -> list[ChatMessage]:
    """시스템 프롬프트 + 최근 문맥 + 새 사용자 입력으로 요청 메시지를 만든다.

    새 입력도 1턴이므로 이전 문맥은 max_turns - 1턴까지 넣는다.
    """
    previous = trim_history(history, max(max_turns - 1, 0))
    return [ChatMessage("system", system_prompt), *previous, ChatMessage("user", user_text)]
