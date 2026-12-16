"""질문에 맞는 도구 묶음만 모델에 보낸다.

실측 (2026-12-14, qwen3 4B, 보조 규칙 끔, 20문장 × 2회):
- 도구 23개를 모두 보냄: 16/20, 14/20 (도구를 안 고르거나 비슷한 도구와 헷갈림)
- 맞는 묶음만 보냄: 19/20, 19/20
- 속도 차이는 없다 (Ollama가 도구 설명 부분을 캐시해 첫 응답 0.08초). 목적은 정확도.

안전 규칙
- 어느 묶음에도 안 걸리면 None → 전체 도구를 보낸다 (예전과 같음, 필요한 도구가 빠지지 않게).
- 바로 앞 대화에서 쓴 도구의 묶음은 계속 포함 ('다시 해줘', '그거 꺼줘' 같은 이어지는 말).
- 묶음은 '무엇을 보여 줄지'만 정한다. 실행 권한·승인은 그대로 ToolRouter가 검사한다.
"""
from __future__ import annotations

import re

from llm.ollama_client import ChatMessage

# 항상 포함 (작고 자주 쓰임)
ALWAYS = {"get_current_time", "get_system_info", "remember"}

GROUPS: dict[str, tuple[set[str], re.Pattern]] = {
    # 기본 도구(ALWAYS)만으로 되는 질문 — 다른 묶음을 보내지 않는다
    "basic": (set(), re.compile(r"몇\s*시|시각|날짜|며칠|요일|배터리|메모리|램|CPU|씨피유|디스크|저장\s*공간|GPU|그래픽|"
                                r"기억해|외워|잊지\s*마|메모해", re.I)),
    "media": ({"set_volume", "change_volume", "set_mute", "get_volume", "media_control", "open_youtube_music"},
              re.compile(r"볼륨|소리|음량|음소거|크게|작게|줄여|키워|높여|낮춰|틀어|들려|재생|노래|음악|곡|멈춰|일시\s*정지|"
                         r"다음|이전|유튜브|뮤직|플레이")),
    "web": ({"open_url", "web_search", "news_search", "get_weather"},
            re.compile(r"날씨|기온|몇\s*도|비\s*(?:와|올|오)|눈\s*(?:와|올|오)|더워|덥|추워|춥|우산|미세\s*먼지|검색|찾아\s*봐|"
                       r"인터넷|웹|사이트|홈페이지|링크|주소|뉴스|기사|시세|주가|환율|올해|요즘|최근|최신|누가|수상|우승|이슈|"
                       r"(?:19|20)\d{2}\s*년|https?://|www\.|\.com|\.kr|네이버|구글|유튜브", re.I)),
    "timer": ({"set_timer", "set_alarm", "list_timers", "cancel_timer"},
              re.compile(r"타이머|알람|깨워|(?:분|초|시간)\s*(?:뒤|후|있다가)|알려\s*줘|맞춰")),
    "clip": ({"read_clipboard", "copy_to_clipboard", "read_screen_text"},
             re.compile(r"클립\s*보드|복사|붙여|(?<!바탕)(?<!바탕 )화면|모니터|스크린|써\s*있|쓰여\s*있|적혀\s*있")),
    "app": ({"open_application", "close_application"},
            re.compile(r"열어|켜|실행|닫아|꺼|종료|띄워|프로그램|앱|메모장|크롬|엣지|계산기|탐색기|그림판|워드|엑셀")),
    "docs": ({"search_documents"},          # 파일 이름 찾기(search_files)는 '파일·폴더' 말이 있을 때만 (files 묶음). 실측: 회의록 질문에 이름 검색을 고름
             re.compile(r"문서|자료|메모(?!장)|노트|보고서|계획서|기획서|이력서|자기\s*소개서|회의록|요구\s*사항|명세서|매뉴얼|"
                        r"정리해\s*(?:둔|놓은)|적어\s*(?:둔|놓은)|써\s*(?:둔|놓은)|작성한|내가\s*쓴|\.docx|\.hwp|\.md|\.txt|PDF", re.I)),
    "files": ({"search_files", "copy_file", "move_file"},
              re.compile(r"파일|폴더|문서|다운로드|바탕\s*화면|옮겨|이동|찾아|어디\s*있")),
}
GROUP_OF = {name: g for g, (names, _) in GROUPS.items() for name in names}
_PLAY = re.compile(r"틀어|재생해|들려")
_BROWSER = re.compile(r"크롬|엣지|웨일|브라우저|인터넷\s*창")
_APP = GROUPS["app"][1]
# '유튜브 뮤직 켜서 ○○ 틀어줘'의 '켜서'는 프로그램 켜기가 아니라 음악 도구가 할 일 (12-16 실측: 크롬을 먼저 열어 3/3 창 두 번)
_MUSIC_OPEN = re.compile(r"(?:유튜브\s*)?뮤직\S*\s*(?:켜|열어|틀)\S*|유튜브\S*\s*(?:켜|열어)\S*")
_MUSIC_WORD = re.compile(r"유튜브|뮤직|노래|곡|음악")


def _recent_tools(history: list[ChatMessage], turns: int = 1) -> set[str]:
    """마지막 사용자 말 이전의 turns턴 안에서 모델이 부른 도구 이름."""
    used: set[str] = set()
    seen_users = 0
    for m in reversed(history):
        if m.role == "user":
            seen_users += 1
            if seen_users > turns + 1:       # 첫 번째 user는 이번 질문
                break
        elif m.role == "assistant" and m.tool_calls:
            used |= {c.name for c in m.tool_calls}
    return used


_NEWS = re.compile(r"뉴스|기사|헤드라인|속보")


def select_tools(user_text: str, history: list[ChatMessage] | None = None) -> set[str] | None:
    """보낼 도구 이름. None이면 전체."""
    text = user_text or ""
    groups = {g for g, (_, pat) in GROUPS.items() if pat.search(text)}
    if not groups:
        return None
    if "app" in groups and _PLAY.search(text) and not _APP.search(_MUSIC_OPEN.sub("", _BROWSER.sub("", text))):
        # '크롬에서 유튜브 뮤직으로 ○○ 틀어줘': 브라우저는 음악 도구가 직접 연다. 실측: 모델이 크롬을 먼저 열어(3/3) 창이 두 번 뜸
        groups.discard("app")
    groups |= {GROUP_OF[n] for n in _recent_tools(history or []) if n in GROUP_OF}
    names = set(ALWAYS)
    for g in groups:
        names |= GROUPS[g][0]
    if _PLAY.search(text) and _MUSIC_WORD.search(text):
        # '○○ 검색을 해서 틀어': 검색은 음악 도구가 한다. 실측(12-16): web_search를 같이 불러 3/3 빈 검색어로 음악 + 웹 검색
        names -= {"web_search", "news_search"}
    if "news_search" in names and _NEWS.search(text):
        # '손흥민 최근 기사 있어?': 실측(12-15) 모델이 web_search를 골라(2/2) 기사 주소 없이 답하거나 주소를 지어냄
        names.discard("web_search")
    return names
