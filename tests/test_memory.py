"""Phase 7: 설정 저장·복원, 장기 기억(명시 저장·관련 기억만), 도구별 제한."""
from __future__ import annotations

import pytest

from agent.agent import Agent
from agent.schemas import NoArgs, Outcome, RiskLevel, ToolResult, ToolSpec
from agent.tool_registry import ToolRegistry
from agent.tool_router import ToolRouter
from app.config import load_config
from core.assistant import Assistant
from database.db import open_database
from database.memories import MemoryNotFoundError, MemoryRepository
from database.repositories import ConversationRepository
from database.settings import SettingsRepository, ToolPermissionRepository
from database.task_history import TaskHistoryRepository
from llm.ollama_client import ChatResult, ToolCall
from memory.long_term_memory import LongTermMemory, stems
from memory.memory_manager import MemoryManager, is_explicit_request, looks_secret
from security.permission_manager import PermissionManager
from security.policy import PermissionLevel, allowed


@pytest.fixture
def db(tmp_path):
    d = open_database(tmp_path / "m.db")
    yield d
    d.close()


# ------------------------------------------------------------------ 설정 (FR-50)

def test_settings_roundtrip_and_validation(db):
    s = SettingsRepository(db)
    s.update({"llm_model": "qwen3:1.7b", "tts_voice": "M2", "tts_for_text": True})
    assert s.load() == {"llm_model": "qwen3:1.7b", "tts_voice": "M2", "tts_for_text": True}
    s.set("tts_for_text", False)
    assert s.get("tts_for_text") is False
    with pytest.raises(KeyError):
        s.set("permission_level", 3)          # 안전 설정은 DB에 저장할 수 없다
    with pytest.raises(ValueError):
        s.set("tts_voice", "X9")
    with pytest.raises(ValueError):
        s.set("llm_model", "a b; rm -rf")


def test_corrupted_setting_is_ignored(db):
    db.query("INSERT INTO user_settings VALUES ('tts_voice', 'ZZ', 't')")
    db.query("INSERT INTO user_settings VALUES ('unknown_key', 'x', 't')")
    db._conn.commit()
    assert SettingsRepository(db).load() == {}


# ------------------------------------------------------------------ 기억 CRUD (FR-51, FR-52)

def test_memory_crud(db):
    mm = MemoryManager(MemoryRepository(db))
    m = mm.add("  아침에는   재즈를 즐겨 듣는다 ")
    assert m.content == "아침에는 재즈를 즐겨 듣는다" and m.source == "manual"
    assert mm.add("아침에는 재즈를 즐겨 듣는다").id == m.id      # 중복 저장 안 함
    m2 = mm.update(m.id, "아침에는 클래식을 즐겨 듣는다")
    assert m2.content.startswith("아침에는 클래식") and m2.updated_at >= m.updated_at
    assert [x.id for x in mm.list()] == [m.id]
    mm.delete(m.id)
    assert mm.list() == []
    with pytest.raises(MemoryNotFoundError):
        mm.delete(m.id)
    with pytest.raises(ValueError):
        mm.add("   ")
    with pytest.raises(ValueError):
        mm.add("가" * 301)


def test_memory_limit(db):
    mm = MemoryManager(MemoryRepository(db), max_memories=2)
    mm.add("하나")
    mm.add("둘둘")
    with pytest.raises(ValueError, match="2개까지"):
        mm.add("셋셋")


@pytest.mark.parametrize("text", ["내 비밀번호는 abcd1234야", "카드번호 1234-5678-9012-3456", "주민번호 900101-1234567",
                                  "OTP 인증번호 기억해", "api key 는 sk-123"])
def test_secrets_are_refused(db, text):
    assert looks_secret(text)
    with pytest.raises(ValueError, match="민감한"):
        MemoryManager(MemoryRepository(db)).add(text)


@pytest.mark.parametrize("text", ["아침엔 재즈 좋아해", "내 생일은 3월 5일이야", "커피는 아이스 아메리카노"])
def test_normal_text_is_not_secret(text):
    assert not looks_secret(text)


@pytest.mark.parametrize("text,expected", [
    ("나 아침엔 재즈 듣는 거 좋아해, 기억해줘", True),
    ("이거 기억해 둬", True),
    ("내 생일 3월 5일인 거 잊지 마", True),
    ("외워 둬, 나 고양이 키워", True),
    ("메모해 줘: 금요일 회의", True),
    ("내가 뭐 좋아한다고 했는지 기억나?", False),
    ("기억이 잘 안 나네", False),
    ("아침 음악 틀어줘", False),
])
def test_explicit_request_detection(text, expected):
    assert is_explicit_request(text) is expected


# ------------------------------------------------------------------ 관련 기억만 (FR-53)

def test_stems_strip_particles_and_stopwords():
    assert stems("나 아침엔 재즈를 좋아해") == {"아침", "재즈"}
    assert "음악" in stems("아침 음악 틀어줘")


MEMORIES = ["아침에는 재즈를 즐겨 듣는다", "고양이 두 마리를 키운다 (이름: 나비, 호랑이)", "커피는 아이스 아메리카노만 마신다",
            "생일은 3월 5일이다", "회사는 판교에 있다", "매운 음식을 잘 못 먹는다"]

# (질문, 들어가야 할 기억 번호, 들어가면 안 되는 기억이 없는지)
CASES = [
    ("아침 음악 틀어줘", {0}),
    ("우리 고양이 이름이 뭐였지?", {1}),
    ("카페 가는데 커피 뭐 시킬까", {2}),
    ("내 생일 언제야?", {3}),
    ("판교 날씨 어때", {4}),
    ("저녁 메뉴 추천해줘, 매운 건 빼고", {5}),
    ("지금 몇 시야?", set()),
    ("볼륨 좀 줄여줘", set()),
    ("메모장 열어줘", set()),
]


@pytest.mark.parametrize("query,expected", CASES)
def test_search_returns_only_relevant(db, query, expected):
    repo = MemoryRepository(db)
    ids = [repo.add(t).id for t in MEMORIES]
    found = {ids.index(s.memory.id) for s in LongTermMemory(repo).search(query)}
    assert found == expected


def test_prompt_block_and_usage_count(db):
    repo = MemoryRepository(db)
    mm = MemoryManager(repo)
    m = mm.add("아침에는 재즈를 즐겨 듣는다")
    mm.add("회사는 판교에 있다")
    block = mm.begin_turn("아침 음악 틀어줘")
    assert "재즈" in block and "판교" not in block and block.startswith("\n\n(참고")
    assert repo.get(m.id).use_count == 1 and [x.id for x in mm.last_used] == [m.id]
    assert mm.begin_turn("지금 몇 시야?") == "" and mm.last_used == []


# ------------------------------------------------------------------ remember 도구 + Assistant

class ScriptLLM:
    model = "fake"

    def __init__(self, script):
        self.script = list(script)
        self.seen: list = []

    def chat(self, messages, *, on_token=None, on_thinking=None, cancel=None, tools=None, **kw):
        self.seen.append((messages, tools))
        return self.script.pop(0) if self.script else ChatResult("네.")


def make_assistant(db, llm, *, level=PermissionLevel.FILES, approver=None):
    memory = MemoryManager(MemoryRepository(db))
    reg = ToolRegistry()
    reg.register(ToolSpec("probe_low", "시험", NoArgs, RiskLevel.LOW, lambda a: ToolResult(True, True, "ok")))
    reg.register(ToolSpec("probe_mid", "시험", NoArgs, RiskLevel.MEDIUM, lambda a: ToolResult(True, True, "ok")))
    for spec in memory.tool_specs():
        if allowed(spec.name, level):
            reg.register(spec)
    router = ToolRouter(reg, PermissionManager(approver, timeout_s=2), TaskHistoryRepository(db))
    a = Assistant(llm, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(llm, reg, router),
                  memory=memory, settings=SettingsRepository(db), tool_permissions=ToolPermissionRepository(db))
    return a


def remember_call(content):
    return ChatResult("", tool_calls=[ToolCall("remember", {"content": content})])


def test_remember_tool_saves_only_on_explicit_request(db):
    llm = ScriptLLM([remember_call("아침에는 재즈를 즐겨 듣는다"), ChatResult("기억했어요.")])
    a = make_assistant(db, llm)
    a.send_text("나 아침엔 재즈 듣는 거 좋아해, 기억해줘")
    out = a.last_tool_outcomes[0]
    assert out.outcome is Outcome.SUCCESS and "기억 #" in out.message
    assert [m.content for m in a.memory.list()] == ["아침에는 재즈를 즐겨 듣는다"]
    assert a.memory.list()[0].source == "chat"
    assert "remember 도구는" in llm.seen[0][0][0].content          # 규칙이 시스템 프롬프트에 있음

    # 부탁하지 않았는데 LLM이 멋대로 저장하려 하면 거부
    llm.script = [remember_call("사용자는 판교에서 일한다"), ChatResult("네.")]
    a.send_text("판교 가는 길 알려줘")
    assert a.last_tool_outcomes[0].outcome is Outcome.FAILED
    assert len(a.memory.list()) == 1


def test_remember_refuses_secret_even_when_asked(db):
    llm = ScriptLLM([remember_call("비밀번호는 abcd1234"), ChatResult("저장하지 않았어요.")])
    a = make_assistant(db, llm)
    a.send_text("내 비밀번호 abcd1234 기억해줘")
    assert a.last_tool_outcomes[0].outcome is Outcome.FAILED and a.memory.list() == []


def test_relevant_memory_goes_into_prompt(db):
    llm = ScriptLLM([ChatResult("재즈 틀어 드릴게요."), ChatResult("네.")])
    a = make_assistant(db, llm)
    a.memory.add("아침에는 재즈를 즐겨 듣는다")
    a.memory.add("회사는 판교에 있다")
    a.send_text("아침 음악 틀어줘")
    sent = llm.seen[0][0][-1].content                                   # LLM에 간 사용자 말
    assert sent.startswith("아침 음악 틀어줘") and "재즈" in sent and "판교" not in sent
    assert "재즈" not in llm.seen[0][0][0].content                     # 시스템 프롬프트에는 없음
    assert [m.content for m in a.last_used_memories] == ["아침에는 재즈를 즐겨 듣는다"]
    stored = a.open_conversation(a.current_conversation_id)
    assert stored[0].content == "아침 음악 틀어줘"                       # DB에는 원래 말만
    a.send_text("지금 몇 시야?")
    assert "참고 —" not in llm.seen[1][0][-1].content
    assert all("참고 —" not in m.content for m in llm.seen[1][0])     # 이전 턴의 참고 글도 문맥에 없음


def test_remember_not_registered_at_read_only_level(db):
    a = make_assistant(db, ScriptLLM([]), level=PermissionLevel.READ_ONLY)
    assert "remember" not in a.agent.registry.names()
    assert "remember 도구는" not in a.system_prompt


# ------------------------------------------------------------------ 도구별 제한 (줄이는 방향만)

def test_disable_tool_blocks_execution_and_persists(db):
    llm = ScriptLLM([ChatResult("", tool_calls=[ToolCall("probe_low", {})]), ChatResult("못 했어요.")])
    a = make_assistant(db, llm)
    a.restrict_tool("probe_low", enabled=False, always_ask=False)
    assert "probe_low" not in a.agent.registry.names()
    assert all(t["function"]["name"] != "probe_low" for t in a.agent.registry.ollama_tools())
    a.send_text("해 줘")
    assert a.last_tool_outcomes[0].outcome is Outcome.UNKNOWN_TOOL      # 실행 안 됨
    # 재시작 흉내: 새 Assistant가 저장된 제한을 다시 적용
    b = make_assistant(db, ScriptLLM([]))
    assert "probe_low" in b.agent.registry.names()
    b.apply_saved_tool_restrictions()
    assert "probe_low" not in b.agent.registry.names()
    row = next(r for r in b.tool_restrictions() if r["name"] == "probe_low")
    assert row["enabled"] is False and row["saved"] is True


def test_always_ask_requires_approval(db):
    asked = []
    llm = ScriptLLM([ChatResult("", tool_calls=[ToolCall("probe_low", {})]), ChatResult("취소했어요.")])
    a = make_assistant(db, llm, approver=lambda req: asked.append(req.tool_name) or False)
    a.restrict_tool("probe_low", enabled=True, always_ask=True)
    a.send_text("해 줘")
    assert asked == ["probe_low"] and a.last_tool_outcomes[0].outcome is Outcome.DENIED


def test_cannot_remove_approval_from_risky_tool(db):
    a = make_assistant(db, ScriptLLM([]))
    a.restrict_tool("probe_mid", enabled=True, always_ask=False)      # 승인을 없애려는 시도
    assert a.agent.router.permissions.effective_risk("probe_mid", RiskLevel.MEDIUM).needs_approval
    row = next(r for r in a.tool_restrictions() if r["name"] == "probe_mid")
    assert row["always_ask"] is True and row["ask_fixed"] is True


def test_cannot_enable_tool_outside_level(db):
    a = make_assistant(db, ScriptLLM([]), level=PermissionLevel.READ_ONLY)
    with pytest.raises(KeyError):
        a.restrict_tool("remember", enabled=True, always_ask=False)   # 등록되지 않은 도구는 켤 수 없다


# ------------------------------------------------------------------ 재실행 후 복원 (build_assistant)

def test_build_assistant_restores_after_restart(tmp_path):
    from app.main import build_assistant
    cfg = load_config(env={"DATA_DIR": str(tmp_path), "LLM_MODEL": "base-model"}, env_file=tmp_path / "none.env")
    a = build_assistant(cfg, approver=None)
    assert a.client.model == "base-model" and "remember" in a.agent.registry.names()
    a.settings.set("llm_model", "other-model")
    a.memory.add("아침에는 재즈를 즐겨 듣는다")
    a.restrict_tool("open_url", enabled=False, always_ask=False)
    a.restrict_tool("set_volume", enabled=True, always_ask=True)

    b = build_assistant(cfg, approver=None)                            # 다시 켬
    assert b.client.model == "other-model"
    assert [m.content for m in b.memory.list()] == ["아침에는 재즈를 즐겨 듣는다"]
    assert "open_url" not in b.agent.registry.names()
    assert b.agent.router.permissions.effective_risk("set_volume", RiskLevel.LOW) is RiskLevel.MEDIUM


# ------------------------------------------------------------------ 실제 LLM: PRD S7 시나리오

def _real_assistant(db, opened):
    from app.config import load_config
    from llm.ollama_client import OllamaClient
    from security.allowlist import Allowlist
    from tests.test_pc_control import FakeOps, FakeVolume
    from tools import build_default_registry
    client = OllamaClient.from_config(load_config())
    if not client.health().model_installed:
        pytest.skip("LLM 미설치")
    memory = MemoryManager(MemoryRepository(db))
    reg = build_default_registry(Allowlist.default(), PermissionLevel.FILES, process_ops=FakeOps(),
                                 volume_backend=FakeVolume(), media_sender=lambda v: True,
                                 url_opener=lambda u: opened.append(u) or True)
    for spec in memory.tool_specs():
        reg.register(spec)
    router = ToolRouter(reg, PermissionManager(lambda r: False, timeout_s=2), TaskHistoryRepository(db))
    # 앱과 같은 구성 (12-15): 문맥 크기·도구 묶음·보조 규칙. 4096 + 도구 전부로는 도구 스키마만 5천 토큰이라 규칙이 잘림
    from agent.tool_selector import select_tools
    from tools.intents import assistant_intent
    return Assistant(client, ConversationRepository(db), max_turns=10, num_ctx=load_config().llm_num_ctx,
                     agent=Agent(client, reg, router, intent_fallback=assistant_intent, tool_selector=select_tools),
                     memory=memory)


@pytest.mark.integration
def test_real_s7_remember_then_use(db):
    """'기억해줘' → 저장 → 새 대화에서 '아침 음악 틀어줘' → 재즈를 연다.

    LLM이 매번 도구를 부르지는 않는다 (기억 없이도 음악 도구 호출 7/10, memory-design.md).
    그래서 두 번째 단계는 3번까지 해 보고 한 번이라도 재즈를 찾으면 통과 (검색어 없이 열기도 가끔 있음).
    """
    from urllib.parse import unquote
    opened: list[str] = []
    a = _real_assistant(db, opened)
    a.send_text("나 아침엔 재즈 듣는 거 좋아해, 기억해줘")
    saved = [m.content for m in a.memory.list()]
    assert len(saved) == 1 and "재즈" in saved[0], saved

    jazz, tries = False, []
    for _ in range(3):
        a.new_conversation()
        opened.clear()
        a.send_text("아침 음악 틀어줘")
        assert [m.content for m in a.last_used_memories] == saved       # 관련 기억을 골랐다
        if any("재즈" in unquote(u) or "jazz" in unquote(u).lower() for u in opened):
            jazz = True
            break
        tries.append(list(opened))
    assert jazz, f"3번 모두 재즈를 찾지 않음 (연 주소: {tries})"


@pytest.mark.integration
def test_real_no_save_without_request(db):
    opened: list[str] = []
    a = _real_assistant(db, opened)
    for text in ["나 판교에서 일해", "요즘 고양이 키우는 게 재밌어", "지금 몇 시야?"]:
        a.send_text(text)
    assert a.memory.list() == []        # 부탁하지 않으면 저장 안 됨 (LLM이 시도해도 코드에서 거부)


def test_mic_device_setting_saved_and_validated(db):
    from database.settings import SettingsRepository
    s = SettingsRepository(db)
    s.set("mic_device", "마이크 배열(디지털 마이크용 인텔® 스마트 사운드 기술)")
    assert s.get("mic_device").startswith("마이크 배열")
    s.set("mic_device", "")                       # 빈 값 = Windows 기본 장치
    assert s.get("mic_device") == ""
    for bad in ("a\nb", "x" * 201):
        with pytest.raises(ValueError):
            s.set("mic_device", bad)


def test_wake_word_setting_defaults_off_and_round_trips(db):
    from database.settings import SettingsRepository
    s = SettingsRepository(db)
    assert s.get("wake_word", False) is False
    s.set("wake_word", True)
    assert s.get("wake_word") is True
    s.set("wake_word", False)
    assert s.get("wake_word") is False


def test_window_settings_round_trip(db):
    from database.settings import SettingsRepository
    s = SettingsRepository(db)
    assert s.get("frameless") is None and s.get("close_to_tray") is None   # 저장 전 → 화면에서 기본값(켜짐)
    s.update({"frameless": False, "close_to_tray": False})
    assert s.get("frameless") is False and s.get("close_to_tray") is False


# ------------------------------------------------------------------ 의미 기반 검색 (가짜 임베딩)

class ConceptEmbedder:
    """단어 묶음(개념)마다 한 축. 같은 개념의 말이면 단어가 달라도 벡터가 가깝다."""
    model = "fake-embed"
    CONCEPTS = [("음악", "노래", "재즈", "곡"), ("커피", "아메리카노", "라떼"), ("강아지", "반려동물", "콩이")]

    def __init__(self):
        self.doc_calls = 0
        self.fail = False

    def _vec(self, text):
        if self.fail:
            raise OSError("ollama down")
        v = [0.0] * (len(self.CONCEPTS) + 1)
        for i, words in enumerate(self.CONCEPTS):
            if any(w in text for w in words):
                v[i] = 1.0
        if not any(v):
            v[-1] = 1.0                                  # 어느 개념도 아님
        return v

    def embed_query(self, text):
        return self._vec(text)

    def embed_docs(self, texts):
        self.doc_calls += len(texts)
        return [self._vec(t) for t in texts]


def semantic_setup():
    from database.memory_vectors import MemoryVectorRepository
    from memory.long_term_memory import LongTermMemory
    db = open_database(":memory:")
    repo = MemoryRepository(db)
    emb = ConceptEmbedder()
    clock = [0.0]
    ltm = LongTermMemory(repo, embedder=emb, vectors=MemoryVectorRepository(db), clock=lambda: clock[0])
    return db, repo, emb, ltm, clock


def test_semantic_search_finds_meaning_without_shared_words():
    db, repo, emb, ltm, _ = semantic_setup()
    jazz = repo.add("나는 재즈를 좋아해")
    repo.add("강아지 이름은 콩이야")
    found = ltm.search("노래 추천해줘")              # 겹치는 단어 없음
    assert [s.memory.id for s in found] == [jazz.id] and found[0].similarity > 0.9 and found[0].score == 0
    assert ltm.last_mode == "semantic"
    assert ltm.search("볼륨 올려줘") == []           # 상관없는 말은 기준 미달


def test_semantic_vectors_cached_recomputed_and_pruned():
    from database.memory_vectors import MemoryVectorRepository
    from memory.long_term_memory import LongTermMemory
    db, repo, emb, ltm, _ = semantic_setup()
    a = repo.add("아메리카노를 마셔")
    b = repo.add("강아지 이름은 콩이야")
    ltm.search("커피")
    assert emb.doc_calls == 2
    ltm.search("커피")
    assert emb.doc_calls == 2                         # 캐시
    fresh = LongTermMemory(repo, embedder=emb, vectors=MemoryVectorRepository(db))
    fresh.search("커피")
    assert emb.doc_calls == 2                         # 다시 켜도 DB에서 읽음
    repo.update(a.id, "라떼를 마셔")
    ltm.search("커피")
    assert emb.doc_calls == 3                         # 내용이 바뀐 것만 다시 계산
    repo.delete(b.id)
    ltm.search("커피")
    assert set(MemoryVectorRepository(db).load("fake-embed")) == {a.id}   # 지운 기억의 벡터도 정리


def test_semantic_failure_falls_back_to_keywords_then_retries():
    db, repo, emb, ltm, clock = semantic_setup()
    m = repo.add("나는 재즈를 좋아해")
    emb.fail = True
    assert [s.memory.id for s in ltm.search("재즈 틀어줘")] == [m.id]   # 키워드로는 찾음
    assert ltm.last_mode == "keyword"
    assert ltm.search("노래 추천해줘") == []
    emb.fail = False
    assert ltm.search("노래 추천해줘") == []           # 5분 동안은 다시 시도하지 않음
    clock[0] += 301
    assert [s.memory.id for s in ltm.search("노래 추천해줘")] == [m.id]


def test_keyword_and_meaning_both_count_in_rank():
    db, repo, emb, ltm, _ = semantic_setup()
    both = repo.add("재즈 음악 좋아해")
    only_meaning = repo.add("노래방 가는 거 좋아해")
    found = ltm.search("재즈 들을래")
    assert found[0].memory.id == both.id and only_meaning.id in [s.memory.id for s in found]


def test_embedder_uses_ipv4_and_cpu():
    from memory.embedder import OllamaEmbedder
    e = OllamaEmbedder("http://localhost:11434/")
    assert e.host == "http://127.0.0.1:11434" and not e.use_gpu


def test_make_embedder_setting():
    from memory.embedder import OllamaEmbedder, OnnxEmbedder, make_embedder
    assert make_embedder("", "http://localhost:11434") is None
    assert make_embedder("off", "http://localhost:11434") is None
    assert isinstance(make_embedder("onnx", "http://localhost:11434"), OnnxEmbedder)   # 만들기만 (모델은 처음 쓸 때 로드)
    o = make_embedder("ollama:embeddinggemma", "http://localhost:11434")
    assert isinstance(o, OllamaEmbedder) and o.model == "embeddinggemma" and o.host == "http://127.0.0.1:11434"
