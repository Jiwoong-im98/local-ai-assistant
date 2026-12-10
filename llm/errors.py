"""LLM 계층 예외 (TRD §3.2). 모든 예외는 사용자에게 보여줄 한국어 메시지를 가진다."""
from __future__ import annotations


class AssistantError(Exception):
    """사용자에게 안내할 수 있는 오류의 기반 클래스.

    TODO(Phase 2): 다른 계층도 쓰게 되면 core/ 로 옮긴다.
    """

    def __init__(self, user_message: str, detail: str = "") -> None:
        super().__init__(detail or user_message)
        self.user_message = user_message


class LLMError(AssistantError):
    pass


class LLMUnavailableError(LLMError):
    def __init__(self, host: str, detail: str = "") -> None:
        super().__init__(
            f"AI 엔진(Ollama)에 연결할 수 없어요 ({host}). Ollama를 켠 뒤 다시 시도해 주세요.", detail)


class ModelNotFoundError(LLMError):
    def __init__(self, model: str, detail: str = "") -> None:
        super().__init__(
            f"모델 '{model}'이(가) 설치되어 있지 않아요. 터미널에서 `ollama pull {model}`로 설치해 주세요.",
            detail)
        self.model = model


class LLMTimeoutError(LLMError):
    def __init__(self, detail: str = "") -> None:
        super().__init__("응답이 너무 오래 걸려 중단했어요. 잠시 후 다시 시도해 주세요.", detail)


class LLMOutOfMemoryError(LLMError):
    def __init__(self, detail: str = "") -> None:
        super().__init__(
            "메모리가 부족해 모델을 실행하지 못했어요. 다른 프로그램을 닫거나 더 작은 모델을 선택해 주세요.",
            detail)


class LLMResponseError(LLMError):
    def __init__(self, detail: str = "") -> None:
        super().__init__("AI 엔진에서 오류가 발생했어요. 잠시 후 다시 시도해 주세요.", detail)
