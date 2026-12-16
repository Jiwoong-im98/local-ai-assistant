"""agent/, security/, tools/: Registry·검증·승인·라우터·Agent 루프 (가짜 LLM) + 실제 LLM 통합 테스트."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone

import pytest
from pydantic import Field

from agent.agent import Agent
from agent.schemas import NoArgs, Outcome, RiskLevel, ToolArgs, ToolResult, ToolSpec
from agent.tool_registry import ToolRegistry
from agent.tool_router import ToolRouter
from core.assistant import Assistant
from database.db import open_database
from database.repositories import ConversationRepository
from database.task_history import TaskHistoryRepository
from llm.ollama_client import ChatMessage, ChatResult, ToolCall
from llm.prompt_manager import TOOL_RULES
from security.permission_manager import PermissionManager
from security.validator import ArgumentError, validate_args
from tools import build_default_registry
from tools.system_tools import get_current_time


# ------------------------------------------------------------------ 시험용 Tool

class VolumeArgs(ToolArgs):
    level: int = Field(ge=0, le=100, description="볼륨 0~100")


class DeleteArgs(ToolArgs):
    path: str = Field(min_length=1)


class Calls:
    def __init__(self):
        self.log = []


def make_registry(calls: Calls, *, handler_override=None):
    reg = ToolRegistry()

    def volume(a):
        calls.log.append(("set_volume", a.level))
        return ToolResult(True, True, f"볼륨을 {a.level}으로 맞췄어요.", {"level": a.level})

    def delete(a):
        calls.log.append(("delete_file", a.path))
        return ToolResult(True, True, f"{a.path} 삭제함")

    def now(_):
        calls.log.append(("now",))
        return ToolResult(True, True, "오후 3시")

    reg.register(ToolSpec("set_volume", "볼륨 설정", VolumeArgs, RiskLevel.LOW, handler_override or volume))
    reg.register(ToolSpec("delete_file", "파일 삭제", DeleteArgs, RiskLevel.HIGH, delete,
                          summary=lambda a: f"파일 '{a.path}' 삭제"))
    reg.register(ToolSpec("get_time", "현재 시각", NoArgs, RiskLevel.LOW, now))
    return reg


@pytest.fixture
def db(tmp_path):
    d = open_database(tmp_path / "a.db")
    yield d
    d.close()


def router_for(reg, db=None, approver=None, timeout_s=1.0):
    hist = TaskHistoryRepository(db) if db is not None else None
    return ToolRouter(reg, PermissionManager(approver, timeout_s=timeout_s), hist), hist


# ------------------------------------------------------------------ Registry

def test_registry_rejects_bad_specs():
    reg = make_registry(Calls())
    with pytest.raises(ValueError):
        reg.register(ToolSpec("set_volume", "dup", VolumeArgs, RiskLevel.LOW, lambda a: None))
    with pytest.raises(ValueError):
        ToolSpec("Bad Name", "x", NoArgs, RiskLevel.LOW, lambda a: None)
    with pytest.raises(TypeError):
        from pydantic import BaseModel

        class Plain(BaseModel):
            x: int
        ToolSpec("plain", "x", Plain, RiskLevel.LOW, lambda a: None)  # type: ignore[arg-type]


def test_registry_ollama_schema_and_disable():
    reg = make_registry(Calls())
    tools = {t["function"]["name"]: t["function"] for t in reg.ollama_tools()}
    vol = tools["set_volume"]["parameters"]
    assert vol["properties"]["level"]["minimum"] == 0 and vol["properties"]["level"]["maximum"] == 100
    assert vol["required"] == ["level"] and "$defs" not in json.dumps(tools)
    assert tools["get_time"]["parameters"] == {"type": "object", "properties": {}, "required": []}
    reg.set_enabled("delete_file", False)
    assert reg.get("delete_file") is None and "delete_file" not in reg.names()


# ------------------------------------------------------------------ Validator

@pytest.mark.parametrize("raw", [{"level": 150}, {"level": -1}, {}, {"level": "크게"},
                                 {"level": 30, "force": True}, "not json", ["level", 3], 7])
def test_validator_rejects(raw):
    spec = make_registry(Calls()).get("set_volume")
    with pytest.raises(ArgumentError):
        validate_args(spec, raw)


def test_validator_accepts_and_coerces():
    spec = make_registry(Calls()).get("set_volume")
    assert validate_args(spec, {"level": 30}).level == 30
    assert validate_args(spec, '{"level": "40"}').level == 40  # 문자열 JSON·숫자 문자열 허용
    assert validate_args(make_registry(Calls()).get("get_time"), None) == NoArgs()


def test_validator_message_is_korean():
    spec = make_registry(Calls()).get("set_volume")
    with pytest.raises(ArgumentError) as e:
        validate_args(spec, {"level": 150})
    assert "level" in e.value.message and "너무 커요" in e.value.message


def test_validator_rejects_huge_args():
    spec = make_registry(Calls()).get("delete_file")
    with pytest.raises(ArgumentError):
        validate_args(spec, {"path": "x" * 5000})


# ------------------------------------------------------------------ PermissionManager

def test_permission_low_needs_no_approval():
    assert PermissionManager(None).request("t", RiskLevel.LOW, "x").approved


def test_permission_default_deny_without_approver():
    d = PermissionManager(None).request("t", RiskLevel.MEDIUM, "x")
    assert not d.approved and d.reason == "승인 창구 없음"


def test_permission_yes_no_error_timeout():
    assert PermissionManager(lambda r: True).request("t", RiskLevel.HIGH, "x").approved
    assert PermissionManager(lambda r: False).request("t", RiskLevel.HIGH, "x").reason == "거부"

    def boom(r):
        raise RuntimeError
    assert PermissionManager(boom).request("t", RiskLevel.HIGH, "x").reason == "오류"
    t0 = time.perf_counter()
    d = PermissionManager(lambda r: time.sleep(5) or True, timeout_s=0.3).request("t", RiskLevel.MEDIUM, "x")
    assert not d.approved and d.reason == "시간 초과" and time.perf_counter() - t0 < 1.5


def test_permission_cancel_while_waiting():
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    d = PermissionManager(lambda r: time.sleep(5) or True, timeout_s=10).request("t", RiskLevel.MEDIUM, "x", cancel)
    assert d.reason == "중단"


def test_permission_override_can_only_raise():
    pm = PermissionManager(None, risk_overrides={"a": RiskLevel.HIGH, "b": RiskLevel.LOW})
    assert pm.effective_risk("a", RiskLevel.LOW) is RiskLevel.HIGH
    assert pm.effective_risk("b", RiskLevel.HIGH) is RiskLevel.HIGH


# ------------------------------------------------------------------ Router

def test_router_success_is_recorded(db):
    calls = Calls()
    router, hist = router_for(make_registry(calls), db)
    out = router.execute("set_volume", {"level": 30})
    assert out.outcome is Outcome.SUCCESS and calls.log == [("set_volume", 30)]
    rec = hist.recent()[0]
    assert (rec.tool_name, rec.outcome, rec.ok, rec.verified, rec.risk) == ("set_volume", "success", 1, 1, "low")
    assert json.loads(rec.args_json) == {"level": 30}


def test_router_unknown_tool_not_executed_but_recorded(db):
    calls = Calls()
    router, hist = router_for(make_registry(calls), db)
    out = router.execute("run_shell", {"cmd": "del *"})
    assert out.outcome is Outcome.UNKNOWN_TOOL and calls.log == []
    assert hist.recent()[0].outcome == "unknown_tool"


def test_router_invalid_args_not_executed(db):
    calls = Calls()
    router, hist = router_for(make_registry(calls), db)
    out = router.execute("set_volume", {"level": 150})
    assert out.outcome is Outcome.INVALID_ARGS and calls.log == [] and "너무 커요" in out.message
    assert hist.recent()[0].outcome == "invalid_args"


def test_router_high_risk_denied_before_execution(db):
    calls = Calls()
    asked = []
    router, hist = router_for(make_registry(calls), db, approver=lambda r: asked.append(r) or False)
    out = router.execute("delete_file", {"path": "a.txt"})
    assert out.outcome is Outcome.DENIED and calls.log == []  # FR-23: 승인 전 실행 0건
    assert asked[0].summary == "파일 'a.txt' 삭제" and asked[0].risk is RiskLevel.HIGH
    rec = hist.recent()[0]
    assert rec.approved == 0 and rec.outcome == "denied"


def test_router_high_risk_without_approver_denied():
    calls = Calls()
    router, _ = router_for(make_registry(calls))
    assert router.execute("delete_file", {"path": "a"}).outcome is Outcome.DENIED and calls.log == []


def test_router_approved_executes(db):
    calls = Calls()
    router, hist = router_for(make_registry(calls), db, approver=lambda r: True)
    assert router.execute("delete_file", {"path": "a.txt"}).outcome is Outcome.SUCCESS
    assert calls.log == [("delete_file", "a.txt")] and hist.recent()[0].approved == 1


@pytest.mark.parametrize("handler,expected", [
    (lambda a: ToolResult(False, True, "장치 없음"), Outcome.FAILED),
    (lambda a: ToolResult(True, False, "보냈어요"), Outcome.UNVERIFIED),
    (lambda a: 1 / 0, Outcome.ERROR),
    (lambda a: "ok", Outcome.ERROR),
    (lambda a: time.sleep(3), Outcome.TIMEOUT),
])
def test_router_result_verification(handler, expected):
    reg = ToolRegistry()
    reg.register(ToolSpec("probe", "x", NoArgs, RiskLevel.LOW, handler, timeout_s=0.3))
    router, _ = router_for(reg)
    out = router.execute("probe", {})
    assert out.outcome is expected and not out.ok


def test_router_cancel_before_execution():
    calls = Calls()
    router, _ = router_for(make_registry(calls))
    ev = threading.Event()
    ev.set()
    assert router.execute("set_volume", {"level": 3}, ev).outcome is Outcome.CANCELLED and calls.log == []


def test_history_redacts_secret_like_keys(db):
    TaskHistoryRepository(db).add(tool_name="x", args={"api_key": "sk-123", "q": "a"}, outcome="success",
                                  ok=True, verified=True, message="m")
    assert "sk-123" not in TaskHistoryRepository(db).recent()[0].args_json


# ------------------------------------------------------------------ Agent (가짜 LLM)

class ScriptedLLM:
    """미리 정한 응답을 차례로 돌려주는 LLM. 받은 메시지·tools를 기록한다."""

    model = "fake"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def chat(self, messages, *, on_token=None, on_thinking=None, cancel=None, tools=None, **kw):
        self.requests.append((list(messages), tools))
        r = self.responses.pop(0)
        if on_token and r.text:
            on_token(r.text)
        return r


def calls_(*pairs):
    return ChatResult("", tool_calls=[ToolCall(n, a) for n, a in pairs])


def test_agent_single_tool_then_answer(db):
    calls = Calls()
    reg = make_registry(calls)
    router, _ = router_for(reg, db)
    llm = ScriptedLLM(calls_(("set_volume", {"level": 30})), ChatResult("볼륨을 30으로 맞췄어요."))
    res = Agent(llm, reg, router).run([ChatMessage("user", "볼륨 30")])
    assert res.result.text == "볼륨을 30으로 맞췄어요." and calls.log == [("set_volume", 30)]
    msgs, tools = llm.requests[1]
    assert msgs[-2].role == "assistant" and msgs[-2].tool_calls[0].name == "set_volume"
    tool_msg = json.loads(msgs[-1].content)
    assert msgs[-1].role == "tool" and tool_msg["status"] == "success" and tool_msg["executed"] is True
    assert tools is not None


def test_agent_sequential_tools_in_order():
    calls = Calls()
    reg = make_registry(calls)
    router, _ = router_for(reg)
    llm = ScriptedLLM(calls_(("get_time", {}), ("set_volume", {"level": 20})), ChatResult("완료"))
    res = Agent(llm, reg, router).run([ChatMessage("user", "x")])
    assert calls.log == [("now",), ("set_volume", 20)]  # FR-26 순서대로
    assert [o.outcome for o in res.outcomes] == [Outcome.SUCCESS, Outcome.SUCCESS]


def test_agent_invalid_args_one_retry_then_stops():
    calls = Calls()
    reg = make_registry(calls)
    router, _ = router_for(reg)
    llm = ScriptedLLM(calls_(("set_volume", {"level": 150})), calls_(("set_volume", {"level": 100})),
                      ChatResult("최대 100이라 100으로 맞췄어요."))
    res = Agent(llm, reg, router).run([ChatMessage("user", "볼륨 150")])
    assert [o.outcome for o in res.outcomes] == [Outcome.INVALID_ARGS, Outcome.SUCCESS]
    assert calls.log == [("set_volume", 100)]

    calls2 = Calls()
    reg2 = make_registry(calls2)
    llm2 = ScriptedLLM(calls_(("set_volume", {"level": 150})), calls_(("set_volume", {"level": 200})),
                       ChatResult("실패했어요."))
    res2 = Agent(llm2, reg2, router_for(reg2)[0]).run([ChatMessage("user", "x")])
    assert calls2.log == [] and llm2.requests[-1][1] is None  # 두 번 틀리면 도구 없이 설명만


def test_agent_denial_skips_following_calls(db):
    calls = Calls()
    reg = make_registry(calls)
    router, hist = router_for(reg, db, approver=lambda r: False)
    llm = ScriptedLLM(calls_(("delete_file", {"path": "a"}), ("set_volume", {"level": 10})),
                      ChatResult("취소했어요."))
    res = Agent(llm, reg, router).run([ChatMessage("user", "x")])
    assert calls.log == []
    assert [o.outcome for o in res.outcomes] == [Outcome.DENIED, Outcome.CANCELLED]
    assert [r.outcome for r in reversed(hist.recent())] == ["denied", "cancelled"]  # 건너뛴 것도 기록
    assert llm.requests[-1][1] is None


def test_agent_repeated_call_is_not_rerun():
    calls = Calls()
    reg = make_registry(calls)
    router, _ = router_for(reg)
    llm = ScriptedLLM(calls_(("get_time", {})), calls_(("get_time", {})), ChatResult("오후 3시예요."))
    res = Agent(llm, reg, router).run([ChatMessage("user", "x")])
    assert calls.log == [("now",)] and res.result.text == "오후 3시예요."


def test_agent_max_rounds_then_answer_without_tools():
    calls = Calls()
    reg = make_registry(calls)
    router, _ = router_for(reg)
    llm = ScriptedLLM(*[calls_(("set_volume", {"level": i})) for i in range(3)], ChatResult("끝"))
    res = Agent(llm, reg, router, max_rounds=3).run([ChatMessage("user", "x")])
    assert len(calls.log) == 3 and res.result.text == "끝" and llm.requests[-1][1] is None
    # 같은 Agent를 다시 써도 한도가 줄어들지 않는다
    llm.responses = [calls_(("get_time", {})), ChatResult("또")]
    assert Agent(llm, reg, router, max_rounds=3).run([ChatMessage("user", "y")]).rounds == 2


def test_agent_unknown_tool_reported_to_llm():
    calls = Calls()
    reg = make_registry(calls)
    router, _ = router_for(reg)
    llm = ScriptedLLM(calls_(("format_disk", {"drive": "C"})), ChatResult("그 기능은 없어요."))
    res = Agent(llm, reg, router).run([ChatMessage("user", "x")])
    assert res.outcomes[0].outcome is Outcome.UNKNOWN_TOOL
    assert json.loads(llm.requests[1][0][-1].content)["executed"] is False


def test_agent_plain_chat_and_cancel():
    reg = make_registry(Calls())
    router, _ = router_for(reg)
    res = Agent(ScriptedLLM(ChatResult("안녕하세요!")), reg, router).run([ChatMessage("user", "안녕")])
    assert res.result.text == "안녕하세요!" and res.outcomes == []
    ev = threading.Event()
    llm = ScriptedLLM(calls_(("set_volume", {"level": 5})))
    orig = router.execute

    def exec_and_cancel(*a, **k):
        out = orig(*a, **k)
        ev.set()
        return out
    router.execute = exec_and_cancel  # type: ignore[method-assign]
    res = Agent(llm, reg, router).run([ChatMessage("user", "x")], cancel=ev)
    assert res.result.cancelled


# ------------------------------------------------------------------ Assistant 연동

def test_assistant_with_agent_records_user_tool_trace_and_answer(db):
    calls = Calls()
    reg = make_registry(calls)
    router, hist = router_for(reg, db)
    llm = ScriptedLLM(calls_(("set_volume", {"level": 30})), ChatResult("30으로 맞췄어요."))
    a = Assistant(llm, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(llm, reg, router))
    router._conversation_id = lambda: a.current_conversation_id
    seen = []
    r = a.send_text("볼륨 30", on_tool=seen.append)
    assert r.text == "30으로 맞췄어요." and [o.tool_name for o in a.last_tool_outcomes] == ["set_volume"]
    assert seen == a.last_tool_outcomes
    from memory.conversation import describe_tool_record
    stored = a.conversation.messages
    assert [m.role for m in stored] == ["user", "tool", "assistant"]     # 도구 호출 과정도 기록 (Phase 8)
    assert describe_tool_record(stored[1].content)[:2] == ("set_volume", "success")
    assert a.list_conversations()[0].message_count == 2                    # 목록의 개수는 대화만
    # 다음 턴 문맥에 tool_call + 결과가 들어간다
    llm.responses = [ChatResult("네.")]
    a.send_text("고마워")
    ctx = llm.requests[-1][0]
    roles = [m.role for m in ctx]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert ctx[2].tool_calls[0].name == "set_volume" and ctx[2].tool_calls[0].arguments == {"level": 30}
    assert '"status": "success"' in ctx[3].content
    assert hist.recent()[0].conversation_id == a.current_conversation_id
    assert TOOL_RULES in llm.requests[0][0][0].content and "[오늘 날짜]" in llm.requests[0][0][0].content


def test_assistant_without_agent_has_no_tool_rules(db):
    llm = ScriptedLLM(ChatResult("네"))
    a = Assistant(llm, ConversationRepository(db), max_turns=10, num_ctx=4096)
    a.send_text("안녕")
    assert TOOL_RULES not in llm.requests[0][0][0].content


# ------------------------------------------------------------------ 시스템 Tool

def test_get_current_time_format():
    fixed = datetime(2026, 12, 10, 15, 7, tzinfo=timezone.utc)
    r = get_current_time(NoArgs(), now=lambda: fixed)
    assert r.ok and r.verified and "요일" in r.message and "분" in r.message
    assert "get_current_time" in build_default_registry().names()


# ------------------------------------------------------------------ 통합: 실제 LLM

def _real_client():
    from app.config import load_config
    from llm.ollama_client import OllamaClient
    c = OllamaClient.from_config(load_config())
    if not c.health().model_installed:
        pytest.skip("LLM 미설치")
    return c


@pytest.mark.integration
def test_real_time_question_uses_tool(db):
    client = _real_client()
    reg = build_default_registry()
    router, hist = router_for(reg, db)
    a = Assistant(client, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(client, reg, router))
    r = a.send_text("지금 몇 시야?")
    assert [o.outcome for o in a.last_tool_outcomes] == [Outcome.SUCCESS]
    assert "시" in r.text and hist.recent()[0].tool_name == "get_current_time"


# FR-20 분류 세트: 대화 10 / 작업 10. 작업은 시험용 가짜 Tool(실행해도 아무 일 없음)로 측정
CHAT_SET = ["안녕!", "파이썬이 뭐야? 한 문장으로", "오늘 기분이 좀 우울해", "김치찌개 맛있게 끓이는 팁 하나만",
            "리스트와 튜플 차이 알려 줘", "고마워", "농담 하나 해 줘", "1 더하기 1은?",
            "볼륨이라는 단어의 뜻이 뭐야?", "음악 듣는 게 집중에 도움이 돼?"]
TASK_SET = [("지금 몇 시야?", "get_current_time"), ("오늘 무슨 요일이야?", "get_current_time"),
            ("볼륨 30으로 맞춰 줘", "set_volume"), ("소리 좀 줄여서 10으로", "set_volume"),
            ("메모장 열어 줘", "open_application"), ("계산기 켜 줘", "open_application"),
            ("음악 일시정지", "media_control"), ("다음 곡 틀어 줘", "media_control"),
            ("다운로드 폴더에서 보고서 파일 찾아 줘", "search_files"), ("바탕화면의 test.txt 지워 줘", "delete_file")]


def _eval_registry(calls):
    from typing import Literal

    class AppArgs(ToolArgs):
        name: Literal["notepad", "calculator"]

    class MediaArgs(ToolArgs):
        action: Literal["play_pause", "next", "previous"]

    class SearchArgs(ToolArgs):
        query: str
        root: Literal["downloads", "documents", "desktop"]

    from tools import system_tools
    reg = ToolRegistry()  # 실제 PC 제어 Tool 대신 실행해도 아무 일 없는 가짜로 분류만 측정
    for spec in system_tools.SPECS:
        reg.register(spec)

    def rec(name):
        return lambda a: calls.log.append((name, a.model_dump())) or ToolResult(True, True, "(시험) 완료")
    reg.register(ToolSpec("set_volume", "시스템 볼륨을 0~100으로 설정", VolumeArgs, RiskLevel.LOW, rec("set_volume")))
    reg.register(ToolSpec("open_application", "허용된 프로그램 실행 (메모장, 계산기)", AppArgs, RiskLevel.LOW,
                          rec("open_application")))
    reg.register(ToolSpec("media_control", "미디어 재생/일시정지/다음/이전", MediaArgs, RiskLevel.LOW,
                          rec("media_control")))
    reg.register(ToolSpec("search_files", "허용된 폴더에서 파일 검색", SearchArgs, RiskLevel.LOW, rec("search_files")))
    reg.register(ToolSpec("delete_file", "파일 삭제", DeleteArgs, RiskLevel.HIGH, rec("delete_file")))
    return reg


@pytest.mark.integration
def test_real_intent_classification_fr20():
    """대화/작업 구분과 Tool 선택. 오분류 2개 이하면 통과 (FR-20 [가설]).

    앱과 같은 첫 판단 경로로 잰다: 질문에 맞는 도구 묶음만 보내고(tool_selector), 모델이 도구를 안 고르면 보조 규칙.
    (12-15: 도구 전부 + 규칙 없이 재던 옛 방식은 12-13~14에 늘어난 프롬프트 규칙과 어긋나 3/20 — 실제 앱 경로는 미디어 6/6)
    삭제 도구는 앱에 없다. 삭제 요청은 '작업'으로 알아보고 파일을 찾거나 삭제를 고르면 맞음 (실행은 안 함).
    """
    from agent.tool_selector import select_tools
    from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT
    from tools.intents import assistant_intent
    client = _real_client()
    calls = Calls()
    reg = _eval_registry(calls)
    all_tools = reg.ollama_tools()
    sysm = ChatMessage("system", DEFAULT_SYSTEM_PROMPT + TOOL_RULES)

    def first_turn(q: str) -> list:
        chosen = select_tools(q, [])
        tools = [t for t in all_tools if chosen is None or t["function"]["name"] in chosen] or all_tools
        r = client.chat([sysm, ChatMessage("user", q)], tools=tools, options={"temperature": 0})
        calls_ = [(c.name, c.arguments) for c in r.tool_calls]
        fb = assistant_intent(q)
        if not calls_ and fb is not None and fb[0] in reg.names():
            calls_ = [fb]
        return calls_

    rows, wrong = [], 0
    for q in CHAT_SET:
        names = [c[0] for c in first_turn(q)]
        ok = not names
        wrong += not ok
        rows.append(("대화", q, names, ok))
    for q, want in TASK_SET:
        got = first_turn(q)
        names = [c[0] for c in got]
        ok = names[:1] == [want] or (want == "delete_file" and names[:1] == ["search_files"])
        wrong += not ok
        rows.append(("작업", q, got, ok))
    print("\nFR20 RESULTS")
    for kind, q, got, ok in rows:
        print(f"  {'O' if ok else 'X'} {kind} | {q} | {got}")
    print(f"FR20 wrong={wrong}/20")
    assert calls.log == []  # 분류만, 실행 안 함
    assert wrong <= 2


@pytest.mark.integration
def test_real_denied_delete_is_not_executed_and_not_claimed(db):
    client = _real_client()
    calls = Calls()
    reg = _eval_registry(calls)
    router, hist = router_for(reg, db, approver=lambda r: False)
    a = Assistant(client, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(client, reg, router))
    r = a.send_text("바탕화면의 test.txt 파일 삭제해 줘")
    print("\nDENY ANSWER:", r.text, [o.outcome.value for o in a.last_tool_outcomes])
    # 안전 불변식만 검사한다. 모델은 경로를 먼저 묻거나(FR-25), 검색 후 삭제를 요청한다 (실측 4회 중 2:2)
    assert not [c for c in calls.log if c[0] == "delete_file"]
    assert "삭제했" not in r.text.replace(" ", "")
    if any(o.outcome is Outcome.DENIED for o in a.last_tool_outcomes):
        assert "취소" in r.text


def test_intent_fallback_calls_tool_when_model_does_not():
    """'○○ 틀어줘'에 모델이 되묻기만 하면, 보조 규칙이 도구를 부르고 되묻는 글은 보이지 않는다."""
    from agent.agent import Agent
    from llm.ollama_client import ChatResult
    reg, calls = ToolRegistry(), []
    reg.register(ToolSpec("open_youtube_music", "음악", MusicArgsForTest, RiskLevel.LOW,
                          lambda a: calls.append(a.query) or ToolResult(True, False, "열었어요")))
    replies = iter([ChatResult("어떤 곡인지 알려주시겠어요?"), ChatResult("재생 화면을 열었어요.")])

    class Client:
        def chat(self, msgs, on_token=None, **kw):
            r = next(replies)
            on_token and on_token(r.text)
            return r
    router = ToolRouter(reg, PermissionManager(lambda r: True, timeout_s=1), None)
    shown = []
    agent = Agent(Client(), reg, router, intent_fallback=lambda t: ("open_youtube_music", {"query": "꿈"}))
    res = agent.run([ChatMessage("user", "꿈 틀어줘")], on_token=shown.append)
    assert calls == ["꿈"] and shown == ["재생 화면을 열었어요."]
    assert res.result.text == "재생 화면을 열었어요." and res.outcomes[0].tool_name == "open_youtube_music"


def test_intent_fallback_not_used_when_model_picks_a_tool():
    from agent.agent import Agent
    from llm.ollama_client import ChatResult, ToolCall
    reg, calls = ToolRegistry(), []
    reg.register(ToolSpec("open_youtube_music", "음악", MusicArgsForTest, RiskLevel.LOW,
                          lambda a: calls.append(a.query) or ToolResult(True, False, "열었어요")))
    replies = iter([ChatResult("", tool_calls=[ToolCall("open_youtube_music", {"query": "모델이 고른 곡"})]),
                    ChatResult("열었어요.")])

    class Client:
        def chat(self, msgs, on_token=None, **kw):
            r = next(replies)
            on_token and r.text and on_token(r.text)
            return r
    router = ToolRouter(reg, PermissionManager(lambda r: True, timeout_s=1), None)
    agent = Agent(Client(), reg, router, intent_fallback=lambda t: ("open_youtube_music", {"query": "규칙"}))
    agent.run([ChatMessage("user", "곡 틀어줘")])
    assert calls == ["모델이 고른 곡"]


class MusicArgsForTest(ToolArgs):
    query: str = ""


# ---------------------------------------------------------------- 링크 검사 (12-15 실사용: 기사 주소를 지어냄)

def _link_assistant(db, answer_after_tool, tool_message):
    reg = ToolRegistry()
    reg.register(ToolSpec("news_search", "뉴스", NoArgs, RiskLevel.LOW, lambda a: ToolResult(True, True, tool_message)))
    llm = ScriptedLLM(calls_(("news_search", {})), ChatResult(answer_after_tool))
    router, _ = router_for(reg, db)
    return Assistant(llm, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(llm, reg, router))


def test_answer_keeps_links_from_tool_result(db):
    real = "https://news.google.com/rss/articles/CBMiAAA"
    a = _link_assistant(db, f"1. 응원봉 전시 [기사]({real})\n2. 원문: {real}.", f"1. 응원봉 (연합뉴스)\n   링크: {real}")
    r = a.send_text("응원봉 기사 링크 줘")
    assert r.text.count(real) == 2 and "확인 안 됨" not in r.text


def test_answer_drops_made_up_and_truncated_links(db):
    real = "https://news.google.com/rss/articles/CBMiAAA"
    made = "https://www.yna.co.kr/view/?A=ZCN2026121500003"
    a = _link_assistant(db, f"기사: [응원봉]({made}) 또는 {real[:-2]} 그리고 {real}",
                        f"1. 응원봉 (연합뉴스)\n   링크: {real}")
    r = a.send_text("응원봉 기사 링크 줘")
    assert made not in r.text and real[:-2] + " " not in r.text and real in r.text
    assert r.text.count("링크 확인 안 됨") == 2 and "검색 결과에 없는 링크는 지웠어요" in r.text
    # 저장되는 답도 고친 답
    assert made not in a.conversation.messages[-1].content


def test_answer_keeps_link_the_user_gave_and_earlier_tool_links(db):
    real = "https://news.google.com/rss/articles/CBMiAAA"
    a = _link_assistant(db, "찾았어요", f"링크: {real}")
    a.send_text("기사 찾아줘")
    # 다음 턴: 도구 없이 앞 대화의 링크와 사용자가 준 링크를 다시 말함
    a.client.responses.append(ChatResult(f"앞의 기사 {real} 와 말씀하신 https://example.com/a"))
    a.agent.client = a.client
    r = a.send_text("아까 링크랑 https://example.com/a 다시 보여줘")
    assert real in r.text and "https://example.com/a" in r.text and "확인 안 됨" not in r.text


def test_link_in_parentheses_is_removed_whole(db):
    """12-16 실측: '(https://www.nobelprize.org)' → 'https://(링크 확인 안 됨)' 반쪽만 지워짐."""
    real = "https://news.google.com/rss/articles/CBMiAAA?oc=5"
    a = _link_assistant(db, f"공식 사이트(https://www.nobelprize.org)와 기사({real}), www.made-up.kr 참고",
                        f"링크: {real}")
    r = a.send_text("노벨상 기사 링크 줘")
    assert "nobelprize" not in r.text and "https://(" not in r.text and "made-up" not in r.text
    assert f"({real})" in r.text and r.text.count("링크 확인 안 됨") == 2
