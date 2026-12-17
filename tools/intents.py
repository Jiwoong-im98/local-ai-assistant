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

# '…기억해줘' — 실측(12-15): 모델이 remember 없이 "기억했어요"라고만 답함(저장 0). 저장 부탁이면 remember를 보충.
# 저장할지는 remember 도구가 다시 검사한다 (명시 요청·민감 정보, memory/memory_manager.py).
_REMEMBER = re.compile(r"[,.\s]*(?:이거\s*|이것\s*|그거\s*)?(?:꼭\s*)?(?:기억\s*해\s*(?:줘|둬|놔|주세요|줄래)|외워\s*(?:줘|둬|놔)?|"
                       r"잊지\s*(?:마|말아\s*줘)|메모\s*해\s*(?:줘|둬))[.!~\s]*$")
# '타이머 꺼 줘' — 실측(12-15): 모델이 목록만 보고 '껐다'고 답함 → 끄기 요청은 cancel_timer를 꼭 보이게·보충
_TIMER_CANCEL = re.compile(r"(타이머|알람).{0,10}(꺼|끄|취소|없애|지워|그만|멈춰)")
# '밖에 추워?' — 실측(12-15): 날씨 도구 없이 되물음. 날씨·기온을 묻는 말이면 기본 도시 날씨
_WEATHER = re.compile(r"날씨|기온|몇\s*도야|추워|춥니|춥나|추울까|더워|덥니|더울까|비\s*(?:와|올|오)|눈\s*(?:와|올|오)|우산")
_WEATHER_NOT = re.compile(r"에어컨|난방|보일러|선풍기|히터|온도\s*(?:올|내|높|낮)|GPU|CPU|그래픽|노래|음악")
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


# '연예 뉴스 가져와', '반도체 기사 링크 줘' → news_search (12-15: 웹 검색은 기사 주소가 없어 모델이 링크를 지어냄)
_NEWS = re.compile(r"뉴스|기사|헤드라인|속보")
_NEWS_NOT = re.compile(r"파일|폴더|문서|다운로드|바탕\s*화면|기사\s*(?:님|아저씨|자격)|운전\s*기사")
_NEWS_DROP = re.compile(r"(?:구글|네이버|인터넷|웹)(?:에서|으로|로)?|최신|최근|요즘|오늘|현재|지금|주요(?:한)?|관련(?:된)?|"
                        r"(?:뉴스|기사|헤드라인|속보)(?:들)?(?:의)?|링크|출처|주소|(?:도|좀|를|을|이|가|는)(?=\s|$)|"
                        r"검색해\s*(?:서|줘|봐)?|찾아\s*(?:서|줘|봐)?|가져와\s*(?:봐|바|줘)?|보여\s*줘|알려\s*줘|있어|뭐야|"
                        r"줘|봐|[?？.!,]")


def news_query(text: str) -> str:
    q = " ".join(_NEWS_DROP.sub(" ", _WAKE.sub("", text or "")).split())
    return q if len(q) >= 2 else "주요 뉴스"


def search_query(text: str) -> str:
    t = _WAKE.sub("", text or "")
    t = _SEARCH_TAIL.sub("", t)
    t = _SEARCH_LEAD.sub("", t)
    t = re.sub(r"[?？]\s*$", "", t.strip())
    return t.strip(" ,.")


# '내 문서에서 ○○ 찾아줘', '문서 중에 ○○ 관련 있어?' → 문서 내용 검색 (파일 이름 검색과 구분)
_DOC_ASK = re.compile(r"(?:내\s*)?(?:문서|자료|메모|노트)(?:들)?\s*(?:에서|중에서|중에|속에서|안에서)\s*(.+?)\s*"
                      r"(?:찾아|검색|알려|보여|있어|있나|있는지|뭐라고)")
# 주제로 내가 써 둔 문서를 찾는 말 ('요구사항 정리해 둔 문서 있어?', '회의록 중에 결정된 거 있어?')
_DOC_NOUN = re.compile(r"회의록|보고서|계획서|기획서|자기\s*소개서|이력서|명세서|매뉴얼|요구\s*사항|정리해\s*(?:둔|놓은)|"
                       r"적어\s*(?:둔|놓은)|써\s*(?:둔|놓은)|내가\s*(?:정리|적|쓴|작성)")
_DOC_VERB = re.compile(r"찾아|알려|있어|있나|있는지|뭐라고|요약|보여|뭐였")
_DOC_NOT = re.compile(r"파일|이름|폴더|옮겨|복사|이동|열어|인터넷|웹|검색해")
_DOC_DROP = re.compile(r"내용|내가|나의|내|정리해\s*(?:둔|놓은)|적어\s*(?:둔|놓은)|써\s*(?:둔|놓은)|작성한|문서|자료|"
                       r"중에서|중에|에서|있어|있나|있는지|찾아\s*줘|찾아|알려\s*줘|보여\s*줘|뭐라고|요약해\s*줘|요약|"
                       r"관련(?:된)?|내용|부분|거|것|좀|[?.!,]")
# '○○ 몇 단계로 나눠 놨었지? 내 문서에서 찾아줘' — 찾을 내용이 앞에 오고 '문서에서 찾아줘'가 뒤에 (실측: 모델이 도구 없이 답함)
_DOC_ASK_TAIL = re.compile(r"^(.+?)[\s?.,!]*(?:내\s*)?(?:문서|자료|메모|노트)(?:들)?\s*(?:에서|중에서|중에|안에서)\s*"
                           r"(?:좀\s*)?(?:찾아|검색|알려|확인)")
_DOC_TAIL = re.compile(r"\s*(?:관련(?:된)?|에\s*대한|대해|내용|부분|거|것)(?:\s*(?:을|를|이|가))?\s*$")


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
    m = _REMEMBER.search(t)
    if m:
        content = t[:m.start()].strip(" ,.")
        if len(content) >= 2:
            return "remember", {"content": content}
    if _TIMER_CANCEL.search(t):
        return "cancel_timer", {}
    if _WEATHER.search(t) and not _WEATHER_NOT.search(t):
        day = "tomorrow" if "내일" in t else "today"
        return "get_weather", {"day": day}
    if _SYSINFO.search(t) and _SYSINFO_ASK.search(t):
        return "get_system_info", {}
    if _CLIPBOARD.search(t) and _CLIP_READ.search(t) and not _CLIP_WRITE.search(t):
        return "read_clipboard", {}
    if _SCREEN.search(t) and _SCREEN_READ.search(t) and "밝기" not in t:
        return "read_screen_text", {}
    m2 = _DOC_ASK_TAIL.search(t)
    if m2 and not _DOC_NOT.search(m2.group(1)):
        q = " ".join(_DOC_DROP.sub(" ", m2.group(1)).split())
        if len(q) >= 2:
            return "search_documents", {"query": q}
    m = _DOC_ASK.search(t)
    if m:
        q = m.group(1)
        for _ in range(3):                       # '관련 내용을' 처럼 겹친 꼬리
            q = _DOC_TAIL.sub("", q).strip(" ,.?")
        if len(q) >= 2:
            return "search_documents", {"query": q}
    if _DOC_NOUN.search(t) and _DOC_VERB.search(t) and not _DOC_NOT.search(t):
        q = " ".join(_DOC_DROP.sub(" ", t).split())
        if len(q) >= 2:
            return "search_documents", {"query": q}
    if _NEWS.search(t) and not _NEWS_NOT.search(t):
        return "news_search", {"query": news_query(t)}
    if _SEARCH_TAIL.search(t) and not re.search(r"파일|폴더|문서|다운로드|바탕\s*화면|\.[A-Za-z0-9]{2,4}\b", t):
        q = search_query(t)
        if len(q) >= 2:
            return "web_search", {"query": q}
    if _RECENT.search(t) and not _RECENT_NOT.search(t):
        q = recent_query(t)
        if len(q) >= 2:
            return "web_search", {"query": q}
    return None
