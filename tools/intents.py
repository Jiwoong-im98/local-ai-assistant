"""보조 규칙: 모델이 첫 응답에서 도구를 고르지 않았을 때만, 분명한 문장을 도구로 잇는다 (Agent.intent_fallback).

실측 (qwen3 4B): '복사한 거 요약해줘', '화면에 뭐라고 써 있는지 읽어줘'에서 모델이 도구 대신 "확인해 주시겠어요?"라고
되물었다. 규칙으로 부른 도구도 ToolRouter(검증·권한 단계·승인)를 똑같이 거친다 → 화면 읽기는 여전히 승인 창이 뜬다.
"""
from __future__ import annotations

import re

from tools.youtube_search import music_intent

_WAKE = re.compile(r"^\s*(?:고라|구라)야?[\s,]*")

_CLIPBOARD = re.compile(r"(클립\s*보드|복사(?:한|해\s*둔|해\s*놓은|된)\s*(?:거|것|글|내용|문장))")
_CLIP_READ = re.compile(r"(읽어|요약|뭐|무슨|보여|알려|정리|번역|설명|확인)")
_CLIP_WRITE = re.compile(r"(복사해\s*줘|넣어\s*줘|붙여)")

# 'N분 뒤에 알려줘' — 실측: 모델이 도구를 안 부르고 "타이머를 설정했어요"라고만 답한 적이 있음 (거짓 완료)
_TIMER = re.compile(r"(?:(\d+)\s*시간)?\s*(?:(\d+)\s*분)?\s*(?:(\d+)\s*초)?\s*(?:뒤|후|있다가)에?\s*"
                    r"(?:좀\s*)?(?:알려|깨워|불러|말해)")

_SYSINFO = re.compile(r"(메모리|램|RAM|CPU|씨피유|배터리|디스크|저장\s*공간|남은\s*용량|GPU|그래픽\s*카드|VRAM)", re.I)
_SYSINFO_ASK = re.compile(r"(얼마|몇|상태|사용|어때|남았|확인)")

_SCREEN = re.compile(r"(화면|모니터|스크린)")
_SCREEN_READ = re.compile(r"(읽어|써\s*있|쓰여\s*있|적혀\s*있|뭐라고|요약|글자|내용)")

_SEARCH_TAIL = re.compile(r"\s*(?:좀\s*)?(?:인터넷|웹|구글|네이버)?(?:에서|으로|로)?\s*(?:좀\s*)?"
                          r"(?:검색해\s*(?:줘|봐|볼래|주세요)?|찾아\s*(?:줘|봐|봐줘|주세요)|검색)\s*[.?!]*\s*$")
_SEARCH_LEAD = re.compile(r"(?:인터넷|웹|구글|네이버)(?:에서|으로|로)\s*")


# 학습 이후일 수 있는 질문 — 실측: 모델이 검색 없이 "아직 발표 안 됨"이라고 하거나, 검색하지 않고 "검색해 보니"라고 했다
_RECENT = re.compile(r"(올해|요즘|최근|최신|이번\s*(?:주|달)|오늘\s*(?:뉴스|소식)|시세|주가|환율|"
                     r"(?:19|20)\d{2}\s*년?\s*(?:주요|이슈|사건|뉴스|소식|수상|우승)|"
                     r"누가\s*(?:받았|이겼|우승|당선|뽑혔)|수상자|우승팀|당선자)")
_RECENT_NOT = re.compile(r"(날씨|기온|비\s*와|몇\s*시|시간|타이머|알람|파일|폴더|볼륨|음악|노래|틀어|기억|메모리|배터리|"
                         r"몇\s*살|나이|요일|며칠|무슨\s*날|(?:^|\s)(?:내|제|나의)\s)")
_ASK_TAIL = re.compile(r"\s*(?:좀\s*)?(?:말해\s*(?:봐|줘)|알려\s*(?:줘|줄래)|어때|어떻게\s*돼|뭐야|있어)\s*[?？.!]*\s*$")


def recent_query(text: str) -> str:
    t = _ASK_TAIL.sub("", _WAKE.sub("", text or "")).strip(" ?？.!,")
    return t


def search_query(text: str) -> str:
    t = _WAKE.sub("", text or "")
    t = _SEARCH_TAIL.sub("", t)
    t = _SEARCH_LEAD.sub("", t)
    t = re.sub(r"[?？]\s*$", "", t.strip())
    return t.strip(" ,.")


def assistant_intent(text: str) -> tuple[str, dict] | None:
    t = (text or "").strip()
    if not t or len(t) > 120:
        return None
    hit = music_intent(t)
    if hit:
        return hit
    m = _TIMER.search(t)
    if m and any(m.groups()):
        h, mi, s = (int(g or 0) for g in m.groups())
        if 0 < h * 3600 + mi * 60 + s <= 24 * 3600:
            return "set_timer", {"hours": h, "minutes": mi, "seconds": s}
    if _SYSINFO.search(t) and _SYSINFO_ASK.search(t):
        return "get_system_info", {}
    if _CLIPBOARD.search(t) and _CLIP_READ.search(t) and not _CLIP_WRITE.search(t):
        return "read_clipboard", {}
    if _SCREEN.search(t) and _SCREEN_READ.search(t) and "밝기" not in t:
        return "read_screen_text", {}
    if _SEARCH_TAIL.search(t) and not re.search(r"(파일|폴더|문서)", t):
        q = search_query(t)
        if len(q) >= 2:
            return "web_search", {"query": q}
    if _RECENT.search(t) and not _RECENT_NOT.search(t):
        q = recent_query(t)
        if len(q) >= 2:
            return "web_search", {"query": q}
    return None
