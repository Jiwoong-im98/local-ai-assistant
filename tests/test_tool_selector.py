"""질문에 맞는 도구 묶음 고르기 (agent/tool_selector.py) + Agent 연결."""
from __future__ import annotations

import pytest

from agent.tool_selector import ALWAYS, GROUPS, select_tools
from llm.ollama_client import ChatMessage, ToolCall


def groups_of(names):
    return {g for g, (tools, _) in GROUPS.items() if tools and tools <= names}


@pytest.mark.parametrize("text,want", [
    ("오늘 날씨 어때?", {"web"}),
    ("요즘 비트코인 시세 어때?", {"web"}),
    ("라면 3분 타이머 맞춰줘", {"timer"}),
    ("내일 아침 7시 반에 깨워줘", {"timer"}),
    ("내가 복사한 거 요약해줘", {"clip"}),
    ("아이유 좋은 날 틀어줘", {"media"}),
    ("메모장 열어줘", {"app"}),
    ("다운로드에 있는 보고서 문서로 옮겨줘", {"files", "docs"}),   # 문서 내용 검색도 같이 (해 없음)
    ("배터리 몇 퍼센트야", set()),
    ("지금 몇 시야?", set()),
])
def test_select_groups(text, want):
    names = select_tools(text)
    assert names is not None and ALWAYS <= names and groups_of(names) == want


@pytest.mark.parametrize("text", ["안녕 고라야", "고마워", "다시 해줘"])
def test_no_match_sends_all(text):
    assert select_tools(text) is None


def test_previous_turn_tools_stay_for_follow_up():
    history = [ChatMessage("user", "볼륨 30으로 해줘"),
               ChatMessage("assistant", "", tool_calls=[ToolCall("set_volume", {"level": 30})]),
               ChatMessage("tool", "{}", tool_name="set_volume"),
               ChatMessage("assistant", "30으로 맞췄어요")]
    names = select_tools("메모장 열어줘", history)
    assert {"set_volume", "open_application"} <= names


def test_agent_sends_only_selected_tools_and_keeps_fallback_tool():
    from agent.agent import Agent
    from agent.schemas import NoArgs, RiskLevel, ToolResult, ToolSpec
    from agent.tool_registry import ToolRegistry

    class Client:
        def __init__(self):
            self.tools = []

        def chat(self, msgs, on_token=None, on_thinking=None, cancel=None, tools=None):
            from llm.ollama_client import ChatResult
            self.tools.append([t["function"]["name"] for t in tools] if tools else None)
            return ChatResult(text="네")

    reg = ToolRegistry()
    for name in ("get_current_time", "set_volume", "web_search", "read_clipboard"):
        reg.register(ToolSpec(name, name, NoArgs, RiskLevel.LOW, lambda a: ToolResult(True, True, "ok")))
    client = Client()
    agent = Agent(client, reg, router=None, tool_selector=lambda text, hist: {"get_current_time", "set_volume"},
                  intent_fallback=lambda text: None)
    agent.run([ChatMessage("user", "볼륨")])
    assert sorted(client.tools[0]) == ["get_current_time", "set_volume"]
    # 보조 규칙이 고른 도구는 묶음 밖이어도 보낸다
    from agent.schemas import Outcome, ToolOutcome

    class Router:
        def execute(self, name, args, cancel=None):
            return ToolOutcome(name, args, Outcome.SUCCESS, "ok")

    client2 = Client()
    Agent(client2, reg, router=Router(), tool_selector=lambda t, h: {"set_volume"},
          intent_fallback=lambda t: ("web_search", {})).run([ChatMessage("user", "x")])
    assert sorted(client2.tools[0]) == ["set_volume", "web_search"]
    # 고르는 함수가 None → 전체
    client3 = Client()
    Agent(client3, reg, router=None, tool_selector=lambda t, h: None).run([ChatMessage("user", "x")])
    assert len(client3.tools[0]) == 4


@pytest.mark.parametrize("text,app", [
    ("크롬에서 유튜브 뮤직으로 뉴진스 틀어줘", False),   # 브라우저는 음악 도구가 연다
    ("엣지로 재즈 틀어줘", False),
    ("메모장 열고 노래 틀어줘", True),                  # 다른 프로그램도 열어야 함
    ("크롬 켜줘", True),
])
def test_browser_named_in_music_request_drops_app_tools(text, app):
    names = select_tools(text)
    assert ("open_application" in names) is app


def test_doc_questions_do_not_send_filename_search_or_screen_tools():
    """실측: '회의록 중에 결정된 거 있어?'에 이름 검색을 고름 / '바탕화면'의 '화면'으로 화면 읽기 묶음이 붙음."""
    assert "search_files" not in select_tools("회의록 중에 결정된 거 있어?")
    names = select_tools("바탕화면에 자기소개서 파일 어디 있어?")
    assert "search_files" in names and "read_screen_text" not in names
    assert "read_screen_text" in select_tools("지금 화면에 뭐라고 써 있어?")


def test_music_open_words_do_not_send_app_or_web_tools():
    """12-16 실측(앱 구성): '유튜브 뮤직 켜서 … 틀어줘' 크롬 먼저 열기 3/3, '검색을 해서 틀어' 웹 검색 같이 부름 3/3."""
    from agent.tool_selector import select_tools
    a = select_tools("크롬으로 유튜브 뮤직 켜서 아이유 노래 틀어줘", [])
    assert "open_youtube_music" in a and "open_application" not in a
    b = select_tools("일단 크롬 유튜브 뮤직을 틀고 꿈꾸던 어른이 되었나요 검색을 해서 틀어", [])
    assert "open_youtube_music" in b and "web_search" not in b
    assert "open_application" in select_tools("크롬 켜고 유튜브 뮤직 틀어줘", [])     # 크롬을 따로 켜 달라는 말은 그대로
    assert "open_application" in select_tools("메모장 켜고 노래 틀어줘", [])
    assert "web_search" in select_tools("아이유 신곡 검색해줘", [])                  # 틀어 없이 검색만
