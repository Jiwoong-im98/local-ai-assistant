"""OllamaClient 단위 테스트 (가짜 ollama 클라이언트) + 실제 Ollama 통합 테스트."""
from __future__ import annotations

import threading
from types import SimpleNamespace as NS

import httpx
import ollama
import pytest

from app.config import load_config
from llm.errors import (
    LLMOutOfMemoryError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelNotFoundError,
)
from llm.ollama_client import ChatMessage, OllamaClient, split_leaked_thinking
from llm.prompt_manager import build_messages


def chunk(text="", done=False, **stats):
    return NS(message=NS(content=text, thinking=None), done=done, **stats)


class FakeOllama:
    """ollama.Client 대역. chat_effects는 호출마다 순서대로 쓰인다 (예외 또는 반환값/청크 리스트)."""

    def __init__(self, chat_effects=(), models=("qwen3:4b",), list_error=None):
        self.chat_effects = list(chat_effects)
        self.models = models
        self.list_error = list_error
        self.calls = []

    def chat(self, stream=False, **kwargs):
        self.calls.append({"stream": stream, **kwargs})
        effect = self.chat_effects.pop(0)
        if isinstance(effect, Exception):
            raise effect
        if stream:
            return iter(effect)
        return effect

    def list(self):
        if self.list_error:
            raise self.list_error
        return NS(models=[NS(model=m) for m in self.models])


def make(fake, think_values=(False, True)) -> OllamaClient:
    show = {"thinking": {"values": list(think_values)}} if think_values is not None else {}
    return OllamaClient("http://localhost:11434", "qwen3:4b", client=fake,
                        show_fetcher=lambda model: show)


MSGS = [ChatMessage("user", "안녕")]


# ------------------------------------------------------------------ 정상 동작

def test_non_stream_returns_text_and_stats():
    resp = chunk("안녕하세요", done=True, load_duration=2_000_000, prompt_eval_count=10,
                 prompt_eval_duration=50_000_000, eval_count=20, eval_duration=1_000_000_000,
                 total_duration=1_100_000_000)
    fake = FakeOllama([resp])
    r = make(fake).chat(MSGS)
    assert r.text == "안녕하세요" and not r.cancelled
    assert r.stats.tokens_per_s == pytest.approx(20.0)
    assert r.stats.load_ms == pytest.approx(2.0)
    call = fake.calls[0]
    assert call["options"]["num_ctx"] == 4096 and call["think"] is False
    assert call["messages"] == [{"role": "user", "content": "안녕"}]


def test_stream_calls_on_token_and_measures_first_token():
    fake = FakeOllama([[chunk("안녕"), chunk("하세요"), chunk("", done=True, eval_count=2,
                                                           eval_duration=100_000_000)]])
    got = []
    r = make(fake).chat(MSGS, on_token=got.append)
    assert got == ["안녕", "하세요"] and r.text == "안녕하세요"
    assert r.stats.first_token_ms is not None and r.stats.output_tokens == 2


def test_stream_cancel_keeps_partial_text():
    cancel = threading.Event()

    def on_token(t):
        cancel.set()  # 첫 토큰을 받은 직후 취소

    fake = FakeOllama([[chunk("첫"), chunk("둘"), chunk("셋", done=True)]])
    r = make(fake).chat(MSGS, on_token=on_token, cancel=cancel)
    assert r.cancelled and r.text == "첫" and r.stats is None


# ------------------------------------------------------------------ 오류 분류

@pytest.mark.parametrize("exc, expected", [
    (ConnectionError("Failed to connect to Ollama"), LLMUnavailableError),   # 비스트리밍 경로
    (httpx.ConnectError("refused"), LLMUnavailableError),                    # 스트리밍 경로
    (httpx.ConnectTimeout("no answer"), LLMUnavailableError),                # Windows 닫힌 포트
    (httpx.ReadTimeout("slow"), LLMTimeoutError),
    (ollama.ResponseError("model 'qwen3:4b' not found", 404), ModelNotFoundError),
    (ollama.ResponseError("CUDA error: out of memory", 500), LLMOutOfMemoryError),
    (ollama.ResponseError("bad request", 400), LLMResponseError),
])
@pytest.mark.parametrize("stream", [False, True])
def test_errors_are_translated(exc, expected, stream):
    fake = FakeOllama([exc, exc])
    with pytest.raises(expected) as info:
        make(fake).chat(MSGS, on_token=(lambda t: None) if stream else None)
    assert info.value.user_message  # 사용자 안내 문구가 있다


def test_unavailable_message_mentions_ollama():
    fake = FakeOllama([ConnectionError("x")])
    with pytest.raises(LLMUnavailableError) as info:
        make(fake).chat(MSGS)
    assert "Ollama" in info.value.user_message


def test_5xx_is_retried_once():
    ok = chunk("복구", done=True)
    fake = FakeOllama([ollama.ResponseError("internal", 500), ok])
    assert make(fake).chat(MSGS).text == "복구"
    assert len(fake.calls) == 2


def test_5xx_not_retried_after_partial_stream():
    def broken():
        yield chunk("일부")
        raise ollama.ResponseError("internal", 500)

    fake = FakeOllama([broken(), [chunk("다시")]])
    with pytest.raises(LLMResponseError):
        make(fake).chat(MSGS, on_token=lambda t: None)
    assert len(fake.calls) == 1


# ------------------------------------------------------------------ health

def test_health_ok_and_model_missing():
    assert make(FakeOllama(models=["qwen3:4b"])).health().model_installed
    h = make(FakeOllama(models=["qwen3:1.7b"])).health()
    assert h.server_ok and not h.model_installed
    assert isinstance(h.error, ModelNotFoundError)


def test_health_server_down():
    h = make(FakeOllama(list_error=ConnectionError("down"))).health()
    assert not h.server_ok and isinstance(h.error, LLMUnavailableError)


def test_health_matches_latest_tag():
    client = OllamaClient("h", "exaone", client=FakeOllama(models=["exaone:latest"]),
                          show_fetcher=lambda m: {})
    assert client.health().model_installed


# ------------------------------------------------------------------ thinking 처리

def test_thinking_only_model_gets_think_true():
    fake = FakeOllama([chunk("2", done=True)])
    make(fake, think_values=[True]).chat(MSGS)
    assert fake.calls[0]["think"] is True


def test_think_false_kept_when_supported_or_unknown():
    for values in [(False, True), None]:
        fake = FakeOllama([chunk("2", done=True)])
        make(fake, think_values=values).chat(MSGS)
        assert fake.calls[0]["think"] is False


def test_show_failure_falls_back_to_requested():
    def boom(model):
        raise httpx.ConnectError("x")
    fake = FakeOllama([chunk("2", done=True)])
    OllamaClient("h", "m", client=fake, show_fetcher=boom).chat(MSGS)
    assert fake.calls[0]["think"] is False


def test_leaked_thinking_removed_non_stream():
    fake = FakeOllama([chunk("Okay, let me think...\n</think>\n\n안녕하세요.", done=True)])
    r = make(fake).chat(MSGS)
    assert r.text == "안녕하세요." and "let me think" in r.thinking


def test_leaked_thinking_removed_stream_and_on_thinking_called():
    seen = []
    think_chunk = NS(message=NS(content="", thinking="음..."), done=False)
    fake = FakeOllama([[think_chunk, chunk("생각</think>"), chunk("답"), chunk("", done=True)]])
    r = make(fake).chat(MSGS, on_token=lambda t: None, on_thinking=seen.append)
    assert seen == ["음..."] and r.text == "답"


def test_split_leaked_thinking_noop():
    assert split_leaked_thinking("그냥 답") == ("그냥 답", "")


# ------------------------------------------------------------------ 통합 (실제 Ollama)

@pytest.mark.integration
def test_real_server_down_message():
    client = OllamaClient("http://127.0.0.1:9", "qwen3:4b", connect_timeout_s=1,
                          show_fetcher=lambda m: {})
    with pytest.raises(LLMUnavailableError):
        client.chat(MSGS)


@pytest.mark.integration
def test_real_model_not_found():
    cfg = load_config()
    client = OllamaClient(cfg.ollama_host, "no-such-model-xyz:1b")
    with pytest.raises(ModelNotFoundError):
        client.chat(MSGS)


@pytest.mark.integration
def test_real_multiturn_context():
    """1턴에 알려준 정보를 3턴에서 기억하는지 (FR-02)."""
    cfg = load_config()
    client = OllamaClient.from_config(cfg)
    if not client.health().model_installed:
        pytest.skip(f"{cfg.llm_model} 미설치")
    history: list[ChatMessage] = []
    turns = ["제 이름은 민준이고, 좋아하는 과일은 귤이에요. 짧게 인사만 해 주세요.",
             "1 더하기 1은 뭐예요? 숫자만 답해 주세요.",
             "제 이름과 좋아하는 과일이 뭐였죠? 한 문장으로 답해 주세요."]
    answer = ""
    for text in turns:
        r = client.chat(build_messages(history, text, max_turns=cfg.history_max_turns),
                        options={"temperature": 0})
        history += [ChatMessage("user", text), ChatMessage("assistant", r.text)]
        answer = r.text
    assert "민준" in answer and "귤" in answer, answer
    assert "</think>" not in answer


@pytest.mark.integration
def test_real_thinking_only_model_has_clean_content():
    """thinking 전용 모델이라도 본문에 생각 과정이 섞이지 않는다."""
    cfg = load_config()
    client = OllamaClient(cfg.ollama_host, "qwen3:4b", think=False)
    if not client.health().model_installed:
        pytest.skip("qwen3:4b 미설치")
    r = client.chat([ChatMessage("user", "1+1은? 숫자만 답해 주세요.")], on_token=lambda t: None)
    assert "</think>" not in r.text and "2" in r.text, r.text
