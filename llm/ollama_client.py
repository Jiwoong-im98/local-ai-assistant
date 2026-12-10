"""Ollama 채팅 클라이언트 (TRD §3.1). 공식 ollama 패키지를 감싸고 오류를 계층 예외로 바꾼다."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Literal, Protocol

import httpx
import ollama

from llm.errors import (
    LLMError,
    LLMOutOfMemoryError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelNotFoundError,
)

log = logging.getLogger(__name__)

Role = Literal["system", "user", "assistant", "tool"]
_OOM_MARKERS = ("out of memory", "cuda error", "insufficient memory", "requires more system memory")


@dataclass
class ToolCall:
    """LLM이 요청한 Tool 호출 (실행 전, 검증 전 원본)."""

    name: str
    arguments: Any  # 보통 dict. 모델이 문자열 JSON 등을 보낼 수 있어 검증 단계에서 처리


@dataclass
class ChatMessage:
    role: Role
    content: str
    tool_calls: list[ToolCall] | None = None  # role=assistant 일 때 LLM이 요청한 호출
    tool_name: str | None = None              # role=tool 일 때 어떤 Tool의 결과인지

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            d["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}}
                               for c in self.tool_calls]
        if self.tool_name:
            d["tool_name"] = self.tool_name
        return d


@dataclass
class ChatStats:
    """한 번의 응답에 대한 측정값. 시간 단위는 ms."""

    load_ms: float = 0.0
    prompt_tokens: int = 0
    prompt_ms: float = 0.0
    output_tokens: int = 0
    output_ms: float = 0.0
    total_ms: float = 0.0
    first_token_ms: float | None = None  # 클라이언트 측정: 요청 시작 → 첫 내용 토큰
    wall_ms: float = 0.0  # 클라이언트 측정: 요청 시작 → 끝

    @property
    def tokens_per_s(self) -> float:
        return self.output_tokens / (self.output_ms / 1000) if self.output_ms > 0 else 0.0

    @property
    def prompt_tokens_per_s(self) -> float:
        return self.prompt_tokens / (self.prompt_ms / 1000) if self.prompt_ms > 0 else 0.0


@dataclass
class ChatResult:
    text: str
    stats: ChatStats | None = None
    cancelled: bool = False
    thinking: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class HealthStatus:
    server_ok: bool
    model_installed: bool
    models: list[str] = field(default_factory=list)
    error: LLMError | None = None


class LLMClient(Protocol):
    def chat(self, messages: list[ChatMessage], *, on_token: Callable[[str], None] | None = None,
             cancel: threading.Event | None = None) -> ChatResult: ...

    def health(self) -> HealthStatus: ...

    def list_models(self) -> list[str]: ...


THINK_END = "</think>"


def split_leaked_thinking(text: str) -> tuple[str, str]:
    """생각을 끌 수 없는 모델이 본문에 섞어 보낸 '...</think>' 부분을 떼어 낸다.

    Returns: (본문, 떼어 낸 생각). '</think>'가 없으면 (text, "").
    """
    if THINK_END not in text:
        return text, ""
    thought, _, answer = text.rpartition(THINK_END)
    return answer.lstrip(), thought.replace("<think>", "").strip()


def _tool_calls(message: Any) -> list[ToolCall]:
    out = []
    for c in getattr(message, "tool_calls", None) or []:
        fn = getattr(c, "function", None)
        if fn is None and isinstance(c, dict):
            fn = c.get("function")
        name = getattr(fn, "name", None) if not isinstance(fn, dict) else fn.get("name")
        args = getattr(fn, "arguments", None) if not isinstance(fn, dict) else fn.get("arguments")
        if hasattr(args, "items"):
            args = dict(args)
        out.append(ToolCall(name=str(name or ""), arguments=args if args is not None else {}))
    return out


def _ns_to_ms(value: int | None) -> float:
    return (value or 0) / 1_000_000


def _normalize_model(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


class OllamaClient:
    """LLMClient 구현. `client`를 넘기면 그것을 쓴다(테스트용)."""

    def __init__(self, host: str, model: str, *, num_ctx: int = 4096, think: bool = False,
                 temperature: float = 0.7, keep_alive: str | float = "30m",
                 connect_timeout_s: float = 3.0, read_timeout_s: float = 120.0,
                 client: Any | None = None,
                 show_fetcher: Callable[[str], dict[str, Any]] | None = None) -> None:
        self.host = host
        self.model = model
        self.num_ctx = num_ctx
        self.think = think
        self.temperature = temperature
        self.keep_alive = keep_alive
        self._connect_timeout_s = connect_timeout_s
        self._client = client or ollama.Client(
            host=host, timeout=httpx.Timeout(read_timeout_s, connect=connect_timeout_s))
        self._think_values: dict[str, list[bool] | None] = {}
        self._show_fetcher = show_fetcher or self._fetch_show

    @classmethod
    def from_config(cls, cfg: Any) -> "OllamaClient":
        return cls(cfg.ollama_host, cfg.llm_model, num_ctx=cfg.llm_num_ctx, think=cfg.llm_think,
                   temperature=cfg.llm_temperature, keep_alive=cfg.llm_keep_alive,
                   connect_timeout_s=cfg.llm_connect_timeout_s, read_timeout_s=cfg.llm_read_timeout_s)

    # ------------------------------------------------------------------ public

    def chat(self, messages: list[ChatMessage], *, on_token: Callable[[str], None] | None = None,
             on_thinking: Callable[[str], None] | None = None,
             cancel: threading.Event | None = None, options: dict[str, Any] | None = None,
             think: bool | None = None, keep_alive: str | float | None = None,
             tools: list[dict[str, Any]] | None = None) -> ChatResult:
        """메시지를 보내고 응답을 받는다. on_token이 있으면 스트리밍한다.

        tools(JSON Schema 목록)를 주면 LLM이 고른 호출이 ChatResult.tool_calls에 담긴다 (실행은 하지 않음).

        on_thinking은 스트리밍 중 생각(thinking) 조각마다 호출된다 (표시용, 기록되지 않음).

        서버 5xx 오류는 아직 받은 토큰이 없을 때만 1회 재시도한다.
        """
        try:
            return self._chat_once(messages, on_token, on_thinking, cancel, options, think, keep_alive,
                                   tools)
        except LLMResponseError as e:
            if getattr(e, "status_code", 0) >= 500 and not getattr(e, "partial", False):
                log.warning("Ollama 5xx, 1회 재시도: %s", e)
                return self._chat_once(messages, on_token, on_thinking, cancel, options, think,
                                       keep_alive, tools)
            raise

    def health(self) -> HealthStatus:
        """서버 연결과 설정된 모델 설치 여부를 확인한다."""
        try:
            models = self.list_models()
        except LLMError as e:
            return HealthStatus(server_ok=False, model_installed=False, error=e)
        installed = _normalize_model(self.model) in {_normalize_model(m) for m in models}
        err = None if installed else ModelNotFoundError(self.model)
        return HealthStatus(server_ok=True, model_installed=installed, models=models, error=err)

    def list_models(self) -> list[str]:
        """설치된 모델 이름 목록."""
        try:
            resp = self._client.list()
        except Exception as e:  # noqa: BLE001 - 아래에서 분류
            raise self._translate(e) from e
        return [m.model for m in resp.models if m.model]

    def think_values(self, model: str | None = None) -> list[bool] | None:
        """모델이 허용하는 think 값 목록 (/api/show 의 thinking.values). 모르면 None.

        파이썬 클라이언트의 ShowResponse에는 이 필드가 없어 REST로 직접 읽는다.
        """
        model = model or self.model
        if model not in self._think_values:
            try:
                data = self._show_fetcher(model)
                values = (data.get("thinking") or {}).get("values")
                self._think_values[model] = [bool(v) for v in values] if isinstance(values, list) else None
            except Exception as e:  # noqa: BLE001 - 정보 조회 실패는 치명적이지 않다
                log.debug("show 조회 실패(%s): %s", model, e)
                return None
        return self._think_values[model]

    def effective_think(self, requested: bool, model: str | None = None) -> bool:
        """요청한 think 값을 모델이 지원하지 않으면 지원하는 값으로 바꾼다.

        thinking 전용 모델(예: qwen3:4b = Thinking-2507)에 think=False를 보내면 생각이 본문에
        섞여 나온다. 이때 think=True로 보내 Ollama가 thinking 필드로 분리하게 한다.
        """
        values = self.think_values(model)
        if values and requested not in values:
            log.info("모델 %s는 think=%s를 지원하지 않아 %s로 요청합니다", model or self.model,
                     requested, values[0])
            return values[0]
        return requested

    def _fetch_show(self, model: str) -> dict[str, Any]:
        resp = httpx.post(f"{self.host.rstrip('/')}/api/show", json={"model": model},
                          timeout=self._connect_timeout_s + 5)
        resp.raise_for_status()
        return resp.json()

    def unload(self, model: str | None = None) -> None:
        """모델을 메모리에서 내린다 (keep_alive=0)."""
        try:
            self._client.generate(model=model or self.model, prompt="", keep_alive=0)
        except Exception as e:  # noqa: BLE001
            raise self._translate(e, model) from e

    # ------------------------------------------------------------------ internal

    def _chat_once(self, messages, on_token, on_thinking, cancel, options, think,
                   keep_alive, tools=None) -> ChatResult:
        opts = {"num_ctx": self.num_ctx, "temperature": self.temperature, **(options or {})}
        kwargs = dict(
            model=self.model,
            messages=[m.to_dict() for m in messages],
            think=self.effective_think(self.think if think is None else think),
            options=opts,
            keep_alive=self.keep_alive if keep_alive is None else keep_alive,
        )
        if tools:
            kwargs["tools"] = tools
        started = time.perf_counter()
        if on_token is None:
            try:
                resp = self._client.chat(stream=False, **kwargs)
            except Exception as e:  # noqa: BLE001
                raise self._translate(e) from e
            stats = self._stats(resp, started, first_token_at=None)
            text, leaked = split_leaked_thinking(resp.message.content or "")
            thinking = (getattr(resp.message, "thinking", None) or "") + leaked
            return ChatResult(text=text, stats=stats, thinking=thinking,
                              tool_calls=_tool_calls(resp.message))
        return self._stream(kwargs, on_token, on_thinking, cancel, started)

    def _stream(self, kwargs, on_token, on_thinking, cancel, started) -> ChatResult:
        parts: list[str] = []
        thinking: list[str] = []
        first_token_at: float | None = None
        calls: list[ToolCall] = []
        last = None
        stream: Iterator[Any] | None = None
        try:
            stream = self._client.chat(stream=True, **kwargs)
            for chunk in stream:
                if cancel is not None and cancel.is_set():
                    log.info("생성 취소됨 (받은 글자 %d)", sum(map(len, parts)))
                    return ChatResult(text="".join(parts), stats=None, cancelled=True,
                                      thinking="".join(thinking))
                last = chunk
                calls += _tool_calls(chunk.message)
                if getattr(chunk.message, "thinking", None):
                    thinking.append(chunk.message.thinking)
                    if on_thinking is not None:
                        on_thinking(chunk.message.thinking)
                piece = chunk.message.content or ""
                if piece:
                    if first_token_at is None:
                        first_token_at = time.perf_counter()
                    parts.append(piece)
                    on_token(piece)
        except Exception as e:  # noqa: BLE001
            err = self._translate(e)
            err.partial = bool(parts)  # type: ignore[attr-defined]
            raise err from e
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
        stats = self._stats(last, started, first_token_at) if last is not None else None
        # 안전망: 그래도 본문에 생각이 섞였다면 기록용 텍스트에서는 떼어 낸다 (화면에는 이미 출력됨)
        text, leaked = split_leaked_thinking("".join(parts))
        if leaked:
            log.warning("본문에 생각 과정이 섞여 나와 기록에서 제거했습니다 (%d자)", len(leaked))
        return ChatResult(text=text, stats=stats, thinking="".join(thinking) + leaked, tool_calls=calls)

    @staticmethod
    def _stats(resp: Any, started: float, first_token_at: float | None) -> ChatStats:
        now = time.perf_counter()
        return ChatStats(
            load_ms=_ns_to_ms(getattr(resp, "load_duration", 0)),
            prompt_tokens=getattr(resp, "prompt_eval_count", 0) or 0,
            prompt_ms=_ns_to_ms(getattr(resp, "prompt_eval_duration", 0)),
            output_tokens=getattr(resp, "eval_count", 0) or 0,
            output_ms=_ns_to_ms(getattr(resp, "eval_duration", 0)),
            total_ms=_ns_to_ms(getattr(resp, "total_duration", 0)),
            first_token_ms=(first_token_at - started) * 1000 if first_token_at else None,
            wall_ms=(now - started) * 1000,
        )

    def _translate(self, e: Exception, model: str | None = None) -> LLMError:
        """ollama/httpx 예외를 LLMError 계층으로 바꾼다."""
        if isinstance(e, LLMError):
            return e
        # Windows에서는 닫힌 포트가 거부 대신 ConnectTimeout으로 나타난다 → "서버 없음"으로 분류
        if isinstance(e, (ConnectionError, httpx.ConnectError, httpx.ConnectTimeout)):
            return LLMUnavailableError(self.host, str(e))
        if isinstance(e, httpx.TimeoutException):
            return LLMTimeoutError(type(e).__name__)
        if isinstance(e, ollama.ResponseError):
            text = (e.error or "").lower()
            if e.status_code == 404 or ("not found" in text and "model" in text):
                return ModelNotFoundError(model or self.model, e.error)
            if any(m in text for m in _OOM_MARKERS):
                return LLMOutOfMemoryError(e.error)
            err = LLMResponseError(f"{e.status_code}: {e.error}")
            err.status_code = e.status_code  # type: ignore[attr-defined]
            return err
        if isinstance(e, (ollama.RequestError, httpx.HTTPError)):
            return LLMResponseError(f"{type(e).__name__}: {e}")
        raise e
