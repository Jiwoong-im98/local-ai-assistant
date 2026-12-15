"""memory/conversation.py, core/assistant.py — 가짜 LLM으로 대화 기록·문맥·복원 검증."""
from __future__ import annotations

import threading

import pytest

from app.config import load_config
from core.assistant import Assistant
from database.db import open_database
from database.repositories import ConversationRepository
from llm.errors import LLMUnavailableError
from llm.ollama_client import ChatMessage, ChatResult, ChatStats, OllamaClient
from memory.conversation import ConversationManager, complete_turns


class FakeLLM:
    """OllamaClient 대역. 받은 메시지를 기록하고 정해진 답을 돌려준다."""

    model = "fake:1b"

    def __init__(self, reply="네", error=None, cancel_after=None, gate=None):
        self.reply = reply
        self.error = error
        self.cancel_after = cancel_after
        self.gate = gate
        self.calls: list[list[ChatMessage]] = []

    def chat(self, messages, *, on_token=None, on_thinking=None, cancel=None):
        self.calls.append(list(messages))
        if self.gate:
            self.gate.wait(2)
        if self.error:
            raise self.error
        if self.cancel_after is not None:
            return ChatResult(text=self.reply[:self.cancel_after], cancelled=True)
        if on_token:
            on_token(self.reply)
        return ChatResult(text=self.reply, stats=ChatStats(prompt_tokens=10, output_tokens=2, wall_ms=50))


def make(tmp_path, llm=None, max_turns=10, num_ctx=4096, db_name="a.db"):
    db = open_database(tmp_path / db_name)
    return Assistant(llm or FakeLLM(), ConversationRepository(db), max_turns=max_turns, num_ctx=num_ctx)


# ------------------------------------------------------------------ 기록

def test_first_message_creates_conversation_with_title(tmp_path):
    a = make(tmp_path)
    assert a.list_conversations() == []
    a.send_text("오늘 날씨 어때요? 정말 궁금해요")
    [c] = a.list_conversations()
    assert c.title == "오늘 날씨 어때요? 정말 궁금해요" and c.message_count == 2 and c.model == "fake:1b"
    msgs = a.conversation.messages
    assert [(m.role, m.status) for m in msgs] == [("user", "ok"), ("assistant", "ok")]
    assert msgs[1].tokens_out == 2 and msgs[1].latency_ms == 50


def test_new_conversation_is_lazy(tmp_path):
    a = make(tmp_path)
    a.send_text("하나")
    a.new_conversation()
    assert len(a.list_conversations()) == 1  # 빈 대화는 만들지 않음
    a.send_text("둘")
    assert len(a.list_conversations()) == 2


def test_context_includes_previous_turns(tmp_path):
    llm = FakeLLM()
    a = make(tmp_path, llm)
    a.send_text("제 이름은 민준")
    a.send_text("이름이 뭐죠?")
    sent = llm.calls[1]
    assert [m.role for m in sent] == ["system", "user", "assistant", "user"]
    assert sent[1].content == "제 이름은 민준"


def test_cancelled_turn_saved_but_excluded_from_context(tmp_path):
    llm = FakeLLM(reply="긴 응답입니다", cancel_after=2)
    a = make(tmp_path, llm)
    r = a.send_text("취소될 질문")
    assert r.cancelled
    assert [(m.role, m.status, m.content) for m in a.conversation.messages][-1] == ("assistant", "cancelled", "긴 ")
    llm.cancel_after = None
    a.send_text("다음 질문")
    assert [m.content for m in llm.calls[1]][1:] == ["다음 질문"]


def test_llm_error_saved_and_reraised(tmp_path):
    a = make(tmp_path, FakeLLM(error=LLMUnavailableError("http://x")))
    with pytest.raises(LLMUnavailableError):
        a.send_text("안녕")
    last = a.conversation.messages[-1]
    assert last.status == "error" and "Ollama" in last.content


def test_concurrent_send_rejected(tmp_path):
    gate = threading.Event()
    a = make(tmp_path, FakeLLM(gate=gate))
    t = threading.Thread(target=a.send_text, args=("첫 요청",))
    t.start()
    try:
        import time
        for _ in range(50):
            if a._busy.locked():
                break
            time.sleep(0.01)
        with pytest.raises(RuntimeError, match="처리하는 중"):
            a.send_text("두 번째")
    finally:
        gate.set()
        t.join()


# ------------------------------------------------------------------ 문맥 제한

def test_max_turns_limits_context(tmp_path):
    llm = FakeLLM()
    a = make(tmp_path, llm, max_turns=3)
    for i in range(5):
        a.send_text(f"q{i}")
    users = [m.content for m in llm.calls[-1] if m.role == "user"]
    assert users == ["q2", "q3", "q4"]  # 이전 2턴 + 새 입력


def test_token_budget_drops_oldest_turns(tmp_path):
    llm = FakeLLM(reply="짧")
    from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT, today_note
    from memory.conversation import estimate_tokens
    # 대화에 쓸 예산 137토큰 ≈ 280자 (시스템 프롬프트·날짜 줄 길이가 바뀌어도 같게)
    a = make(tmp_path, llm, max_turns=50,
             num_ctx=137 + estimate_tokens(DEFAULT_SYSTEM_PROMPT) + estimate_tokens(today_note()))
    a.send_text("가" * 200)  # 약 104토큰
    a.send_text("나" * 100)
    a.send_text("마지막")
    users = [m.content for m in llm.calls[-1] if m.role == "user"]
    assert users == ["나" * 100, "마지막"]


def test_complete_turns_pairs():
    from database.repositories import StoredMessage as S
    def s(i, role, status="ok"):
        return S(i, 1, role, f"m{i}", status, "text", "t")
    msgs = [s(1, "user"), s(2, "assistant"), s(3, "user"), s(4, "assistant", "error"),
            s(5, "user"), s(6, "user"), s(7, "assistant")]
    assert [[m.id for m in t] for t in complete_turns(msgs)] == [[1, 2], [6, 7]]


# ------------------------------------------------------------------ 재시작 후 복원 (FR-05)

def test_restore_after_restart(tmp_path):
    a = make(tmp_path, db_name="persist.db")
    a.send_text("제 이름은 민준")
    cid = a.current_conversation_id
    a.repo.db.close()

    llm = FakeLLM()
    b = make(tmp_path, llm, db_name="persist.db")
    [c] = b.list_conversations()
    assert c.id == cid
    msgs = b.open_conversation(cid)
    assert [m.content for m in msgs] == ["제 이름은 민준", "네"]
    b.send_text("제 이름이 뭐죠?")
    assert llm.calls[0][1].content == "제 이름은 민준"
    assert len(b.open_conversation(cid)) == 4


def test_delete_current_conversation_resets(tmp_path):
    a = make(tmp_path)
    a.send_text("x")
    cid = a.current_conversation_id
    a.delete_conversation(cid)
    assert a.current_conversation_id is None and a.list_conversations() == []


# ------------------------------------------------------------------ 통합: 실제 모델로 재시작 후 이어가기

@pytest.mark.integration
def test_real_restore_and_continue(tmp_path):
    cfg = load_config()
    client = OllamaClient.from_config(cfg)
    if not client.health().model_installed:
        pytest.skip(f"{cfg.llm_model} 미설치")
    db_path = tmp_path / "real.db"

    db = open_database(db_path)
    a = Assistant(client, ConversationRepository(db), max_turns=10, num_ctx=cfg.llm_num_ctx)
    a.send_text("제 이름은 서연이고, 고양이 두 마리를 키워요. 짧게 대답해 주세요.")
    cid = a.current_conversation_id
    db.close()

    db2 = open_database(db_path)  # 앱 재시작
    b = Assistant(OllamaClient.from_config(cfg), ConversationRepository(db2), max_turns=10,
                  num_ctx=cfg.llm_num_ctx)
    b.open_conversation(cid)
    r = b.send_text("제 이름과 키우는 동물을 한 문장으로 말해 주세요.")
    db2.close()
    assert "서연" in r.text and "고양이" in r.text, r.text
