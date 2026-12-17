"""생활 편의·인터넷 Tool: 개인정보 가리기, 웹 검색·날씨(가짜 인터넷), 타이머, 클립보드, 화면 글자 읽기."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from pydantic import ValidationError

from agent.schemas import NoArgs
from security.redact import redact
from tools import desktop, screen_ocr, web_info


# ------------------------------------------------------------------ 개인정보 가리기

@pytest.mark.parametrize("text,kind", [
    ("주민번호 900101-1234567", "주민번호"),
    ("카드 4111 1111 1111 1111", "카드번호"),
    ("연락처 010-1234-5678", "전화번호"),
    ("사무실 02-123-4567", "전화번호"),
    ("메일 kim@example.com", "이메일"),
    ("비밀번호: hunter2!", "비밀번호"),
    ("password=abc123", "비밀번호"),
    ("계좌 110-123-456789", "계좌번호"),
    ("키 " + "sk-" + "abcdefghij" * 2, "API키"),   # 저장소 비밀키 검사에 걸리지 않게 실행 중에 만든다
])
def test_redact_hides_personal_info(text, kind):
    r = redact(text)
    assert f"[{kind}]" in r.text and r.counts.get(kind) == 1


@pytest.mark.parametrize("text", ["날짜 2026-12-14", "가격 12,000원", "시각 11:48", "버전 3.11.9",
                                  "주문 12-34-56", "숫자 1234 5678 9012 3456"])   # 마지막은 카드 검증(Luhn) 실패
def test_redact_keeps_ordinary_numbers(text):
    r = redact(text)
    assert r.text == text and r.total == 0


# ------------------------------------------------------------------ 웹 검색·날씨 (가짜 인터넷)

DDG = '''
<div class="result results_links results_links_deep web-result ">
 <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fnews.example.com%2Fa&amp;rut=x">노벨 <b>문학상</b> 발표</a>
 <a class="result__snippet" href="#">헝가리 작가가 &quot;수상&quot;했다.</a>
</div>
<div class="result results_links results_links_deep web-result ">
 <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fduckduckgo.com%2Fy.js%3Fad">광고</a>
</div>
<div class="result results_links results_links_deep web-result ">
 <a rel="nofollow" class="result__a" href="https://b.example.com/">두 번째</a>
</div>'''


def test_parse_ddg_real_urls_and_skips_ads():
    res = web_info.parse_ddg(DDG)
    assert [r["url"] for r in res] == ["https://news.example.com/a", "https://b.example.com/"]
    assert res[0]["title"] == "노벨 문학상 발표" and res[0]["snippet"] == '헝가리 작가가 "수상"했다.'


def test_web_search_tool_success_and_handles_offline():
    ok = web_info.web_search(web_info.SearchArgs(query="노벨"), get=lambda u: DDG)
    assert ok.ok and ok.verified and "1. 노벨 문학상 발표" in ok.message   # unverified면 모델이 '확인 못 함'이라 답함
    assert "틀릴 수 있음" in ok.message
    assert "(출처: news.example.com)" in ok.message and "(출처: b.example.com)" in ok.message

    def offline(u):
        raise OSError("down")
    bad = web_info.web_search(web_info.SearchArgs(query="노벨"), get=offline)
    assert not bad.ok and "인터넷" in bad.message


FORECAST = {"current": {"temperature_2m": 6.2, "apparent_temperature": 2.1, "weather_code": 2,
                        "relative_humidity_2m": 58, "wind_speed_10m": 11},
            "daily": {"weather_code": [2, 61], "temperature_2m_max": [7, 9], "temperature_2m_min": [2, 4],
                      "precipitation_probability_max": [57, 80]}}


def fake_get(urls):
    def get(url):
        urls.append(url)
        if "geocoding" in url:
            return json.dumps({"results": [{"name": "하남시", "latitude": 37.5, "longitude": 127.2, "population": 1}]})
        return json.dumps(FORECAST)
    return get


def test_weather_known_city_skips_geocoding():
    urls = []
    r = web_info.make_weather("서울", fake_get(urls))(web_info.WeatherArgs(city="부산광역시", day="tomorrow"))
    assert r.ok and r.verified and r.message.startswith("내일 부산: 약한 비, 최저 4° / 최고 9°, 강수 확률 80%")   # 받아 온 예보는 success (12-15)
    assert len(urls) == 1 and "latitude=35.18" in urls[0]


def test_weather_default_city_and_geocoding():
    urls = []
    w = web_info.make_weather("서울", fake_get(urls))
    assert "오늘 서울: 구름 조금" in w(web_info.WeatherArgs()).message and "지금 6°" in w(web_info.WeatherArgs()).message
    urls.clear()
    assert "하남시" in w(web_info.WeatherArgs(city="하남")).message and "geocoding" in urls[0]


# ------------------------------------------------------------------ 타이머·알람

def make_timers(now=datetime(2026, 12, 14, 23, 50)):
    mgr = desktop.TimerManager(now=lambda: now, start=False)
    return mgr, {s.name: s for s in desktop.make_timer_specs(mgr)}


def test_timer_and_alarm_set_list_fire_cancel():
    mgr, s = make_timers()
    heard = []
    mgr.listeners.append(heard.append)
    assert "3분 타이머" in s["set_timer"].handler(desktop.TimerArgs(minutes=3, label="라면")).message
    assert "내일 07시 30분" in s["set_alarm"].handler(desktop.AlarmArgs(time="07:30")).message   # 지난 시각 → 내일
    assert "오늘 23시 55분" in s["set_alarm"].handler(desktop.AlarmArgs(time="23:55")).message
    listing = s["list_timers"].handler(NoArgs()).message
    assert "1번 '라면' 타이머" in listing and listing.index("1번") < listing.index("3번") < listing.index("2번")
    mgr.fire(1)
    assert heard == ["⏰ 라면 시간이에요!"] and 1 not in mgr.timers
    mgr.fire(1)                                                   # 두 번 울리지 않음
    assert len(heard) == 1
    assert "2번" in s["cancel_timer"].handler(desktop.CancelArgs(timer_id=2)).message
    assert not s["cancel_timer"].handler(desktop.CancelArgs(timer_id=9)).ok
    assert s["cancel_timer"].handler(desktop.CancelArgs()).ok and not mgr.timers


def test_timer_limits():
    with pytest.raises(ValidationError):
        desktop.TimerArgs()                                       # 0초
    with pytest.raises(ValidationError):
        desktop.TimerArgs(hours=24, minutes=1)                    # 24시간 넘음
    with pytest.raises(ValidationError):
        desktop.AlarmArgs(time="25:00")
    mgr, s = make_timers()
    for _ in range(desktop.MAX_TIMERS):
        assert s["set_timer"].handler(desktop.TimerArgs(seconds=10)).ok
    assert not s["set_timer"].handler(desktop.TimerArgs(seconds=10)).ok


def test_real_timer_fires_in_background():
    import threading
    mgr = desktop.TimerManager()
    done = threading.Event()
    mgr.listeners.append(lambda m: done.set())
    desktop.make_timer_specs(mgr)[0].handler(desktop.TimerArgs(seconds=1))
    assert done.wait(3)


# ------------------------------------------------------------------ 클립보드

def test_clipboard_read_redacts_and_copy_verifies():
    box = {"v": "연락처 010-1234-5678 회의는 3시"}
    read, copy = desktop.make_clipboard_specs(lambda: box["v"], lambda t: box.update(v=t))
    r = read.handler(NoArgs())
    assert r.ok and "[전화번호]" in r.message and "010-1234" not in r.message and "전화번호 1개는 가렸어요" in r.message
    assert copy.handler(desktop.CopyArgs(text="안녕")).ok and box["v"] == "안녕"
    box["v"] = None
    assert not read.handler(NoArgs()).ok


# ------------------------------------------------------------------ 화면 글자 읽기

def test_screen_text_redacted_and_errors_reported():
    spec = screen_ocr.make_specs(lambda: "메일 kim@example.com\n회의 3시")[0]
    r = spec.handler(NoArgs())
    assert r.ok and "[이메일]" in r.message and "kim@" not in r.message and "회의 3시" in r.message
    assert spec.summary(NoArgs()).startswith("화면 글자 읽기")

    def no_korean():
        raise RuntimeError("Windows 한국어 OCR이 없어요.")
    assert screen_ocr.make_specs(no_korean)[0].handler(NoArgs()).message == "Windows 한국어 OCR이 없어요."
    assert not screen_ocr.make_specs(lambda: "  ")[0].handler(NoArgs()).ok


def test_screen_ocr_reads_korean_from_image(tmp_path):
    """실제 Windows OCR (화면이 아니라 그림 파일). 한국어 인식기가 없는 PC는 건너뜀."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    fid = QFontDatabase.addApplicationFont("C:/Windows/Fonts/malgun.ttf")   # 오프스크린에서도 한글 글꼴
    family = QFontDatabase.applicationFontFamilies(fid)[0] if fid >= 0 else "Malgun Gothic"
    img = QImage(700, 120, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    p.setFont(QFont(family, 22))
    p.setPen(QColor("black"))
    p.drawText(20, 70, "오늘 할 일 보고서")
    p.end()
    path = tmp_path / "t.png"
    img.save(str(path))
    try:
        text = screen_ocr.run_ocr(path)
    except RuntimeError as e:
        pytest.skip(str(e))
    assert "보고서" in text.replace(" ", "")


# ------------------------------------------------------------------ 보조 규칙 (모델이 도구를 안 골랐을 때만)

@pytest.mark.parametrize("text,want", [
    ("내가 복사한 거 요약해줘", ("read_clipboard", {})),
    ("클립보드에 뭐 있어?", ("read_clipboard", {})),
    ("지금 화면에 뭐라고 써 있는지 읽어줘", ("read_screen_text", {})),
    ("고라야 비트코인 시세 검색해줘", ("web_search", {"query": "비트코인 시세"})),
    ("네이버에서 맛집 찾아줘", ("web_search", {"query": "맛집"})),
    ("아이유 좋은 날 틀어줘", ("open_youtube_music", {"query": "아이유 좋은 날"})),
    ("10분 뒤에 알려줘", ("set_timer", {"hours": 0, "minutes": 10, "seconds": 0})),
    ("1시간 30분 후에 깨워줘", ("set_timer", {"hours": 1, "minutes": 30, "seconds": 0})),
    ("이따가 알려줘", None),
    ("컴퓨터 메모리 얼마나 쓰고 있어?", ("get_system_info", {})),
    ("배터리 몇 퍼센트야", ("get_system_info", {})),
    ("'회의는 3시'를 클립보드에 복사해줘", None),     # 쓰기는 모델에 맡김 (글 내용을 모델이 골라야 함)
    ("화면 밝기 올려줘", None),
    ("요즘 비트코인 시세 어때?", ("web_search", {"query": "요즘 비트코인 시세"})),
    ("올해 노벨 평화상 누가 받았어?", ("web_search", {"query": "올해 노벨 평화상 누가 받았어"})),
    ("2026년 주요 이슈 말해봐", ("web_search", {"query": "2026년 주요 이슈"})),
    ("올해 몇 살이지", None),
    ("올해 크리스마스 무슨 요일이야", None),
    ("오늘 뉴스 알려줘", ("news_search", {"query": "주요 뉴스"})),
    ("최근에 기억한 거 알려줘", None),
    ("요즘 날씨 어때?", ("get_weather", {"day": "today"})),   # 웹 검색이 아니라 날씨 (12-15)
    ("보고서 파일 찾아줘", None),                      # 파일 찾기는 웹 검색이 아님
    ("오늘 날씨 어때?", ("get_weather", {"day": "today"})),
    ("안녕", None),
])
def test_assistant_intent(text, want):
    from tools.intents import assistant_intent
    assert assistant_intent(text) == want


def test_weather_alias_jeju():
    urls = []
    r = web_info.make_weather("서울", fake_get(urls))(web_info.WeatherArgs(city="제주도"))
    assert r.ok and "오늘 제주" in r.message and len(urls) == 1


def test_screen_text_review_before_sending():
    seen = []
    ok = screen_ocr.make_specs(lambda: "메일 kim@example.com\n홍길동 서울시 강남구", review=lambda t: seen.append(t) or True)[0]
    r = ok.handler(NoArgs())
    assert r.ok and seen == ["메일 [이메일]\n홍길동 서울시 강남구"]          # 사용자에게는 가린 글을 보여 줌
    no = screen_ocr.make_specs(lambda: "비밀 회의록", review=lambda t: False)[0].handler(NoArgs())
    assert not no.ok and "비밀 회의록" not in no.message and "보내지 않기로" in no.message
    long = screen_ocr.make_specs(lambda: "가" * 3000, review=lambda t: seen.append(t) or True)[0]
    long.handler(NoArgs())
    assert seen[-1].endswith("…(뒷부분 생략)") and len(seen[-1]) < 1600


def test_intent_weather_and_timer_cancel():
    """실측(12-15): '밖에 추워?'에 날씨 도구 없이 되묻고, '타이머 꺼 줘'에 목록만 보고 '껐다'고 답함."""
    from tools.intents import assistant_intent
    assert assistant_intent("밖에 추워?") == ("get_weather", {"day": "today"})
    assert assistant_intent("현재 날씨") == ("get_weather", {"day": "today"})
    assert assistant_intent("내일 비 와?") == ("get_weather", {"day": "tomorrow"})
    assert assistant_intent("타이머 꺼 줘") == ("cancel_timer", {})
    assert assistant_intent("알람 취소해 줘") == ("cancel_timer", {})
    for not_weather in ["에어컨 온도 올려 줘", "GPU 온도 몇 도야?", "비 오는 날 듣기 좋은 노래 틀어 줘", "3분 타이머 맞춰 줘"]:
        hit = assistant_intent(not_weather)
        assert hit is None or hit[0] != "get_weather", not_weather


def test_timer_tool_descriptions_separate_list_and_cancel():
    from tools.desktop import TimerManager, make_timer_specs
    specs = {s.name: s for s in make_timer_specs(TimerManager(start=lambda *a: None))}
    assert "끄지 않음" in specs["list_timers"].description
    assert "바로" in specs["cancel_timer"].description


def test_system_prompt_has_name_and_copy_rule():
    from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT, TOOL_RULES
    assert "고라" in DEFAULT_SYSTEM_PROMPT
    assert "그대로 옮" in TOOL_RULES


def test_intent_remember_request():
    """실측(12-15): '…기억해줘'에 모델이 도구 없이 '기억했어요'라고만 답함 → 저장 부탁이면 remember 보충."""
    from tools.intents import assistant_intent
    assert assistant_intent("나 아침엔 재즈 듣는 거 좋아해, 기억해줘") == ("remember", {"content": "나 아침엔 재즈 듣는 거 좋아해"})
    assert assistant_intent("내 생일은 5월 3일이야 꼭 기억해 줘!") == ("remember", {"content": "내 생일은 5월 3일이야"})
    assert assistant_intent("차 번호 12가 3456 외워 둬") == ("remember", {"content": "차 번호 12가 3456"})
    for not_save in ["내 생일 기억해?", "기억나?", "기억해 줘", "최근에 기억한 거 알려줘"]:
        hit = assistant_intent(not_save)
        assert hit is None or hit[0] != "remember", not_save


# ---------------------------------------------------------------- 뉴스 (12-15: 기사 링크를 지어내던 문제)

NEWS_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>미디어 아트로 변신한 K팝 응원봉 - 연합뉴스</title>
<link>https://news.google.com/rss/articles/CBMiAAA?oc=5</link>
<pubDate>Tue, 15 Dec 2026 02:06:09 GMT</pubDate><source url="https://www.yna.co.kr">연합뉴스</source></item>
<item><title>두 번째 기사 &amp; 제목 - SBS 뉴스</title>
<link>https://news.google.com/rss/articles/CBMiBBB</link>
<pubDate>bad date</pubDate><source url="https://news.sbs.co.kr">SBS 뉴스</source></item>
<item><title>링크 없는 항목</title><link>javascript:x</link></item>
</channel></rss>"""


def test_news_search_gives_title_source_kst_date_and_link():
    from tools.web_info import NewsArgs, news_search, set_turn_text
    urls = []
    set_turn_text("응원봉 기사 링크 줘")
    r = news_search(NewsArgs(query="응원봉"), get=lambda u: urls.append(u) or NEWS_RSS)
    assert r.ok and r.verified
    assert "미디어 아트로 변신한 K팝 응원봉 (연합뉴스, 2026년 12월 15일 11:06)" in r.message   # 제목 꼬리의 언론사는 뺌, 한국 시각
    assert "링크: https://news.google.com/rss/articles/CBMiAAA?oc=5\n" in r.message           # Google이 준 주소 그대로
    assert "두 번째 기사 & 제목 (SBS 뉴스, )" in r.message and "javascript" not in r.message
    assert "news.google.com/rss/search?" in urls[0] and "when%3A7d" in urls[0]


def test_news_search_generic_uses_headlines_and_retries_once():
    from tools.web_info import NewsArgs, news_search
    urls = []

    def flaky(u):
        urls.append(u)
        if len(urls) == 1:
            raise OSError("일시 오류")
        return NEWS_RSS
    r = news_search(NewsArgs(query="최신 뉴스"), get=flaky)
    assert r.ok and len(urls) == 2 and urls[0].startswith("https://news.google.com/rss?")   # 검색 대신 주요 기사
    bad = news_search(NewsArgs(query="x"), get=lambda u: (_ for _ in ()).throw(OSError()))
    assert not bad.ok and "뉴스를 가져오지 못했어요" in bad.message
    empty = news_search(NewsArgs(query="x"), get=lambda u: "<rss><channel></channel></rss>")
    assert not empty.ok and "찾지 못했어요" in empty.message


def test_news_filler_only_query_gets_top_stories():
    # 12-17 실사용: '오늘 주요 뉴스 알려줘' → 검색어 '주요'로 검색해 '주요뉴스 모음' 글만 나왔다
    from tools.intents import news_query
    from tools.web_info import NewsArgs, is_generic_news, news_search
    assert news_query("오늘 주요 뉴스 알려줘") == "주요 뉴스"
    assert news_query("경제 주요 뉴스 알려줘") == "경제"
    for q in ["주요", "오늘 주요 뉴스", "주요 기사", "오늘의 핫한 이슈"]:
        assert is_generic_news(q), q
    for q in ["경제", "반도체 수출", "주요 경제 뉴스"]:
        assert not is_generic_news(q), q
    urls = []
    news_search(NewsArgs(query="주요"), get=lambda u: urls.append(u) or NEWS_RSS)
    assert urls[0].startswith("https://news.google.com/rss?")


def test_news_search_is_read_only_level_and_in_web_group():
    from agent.tool_selector import select_tools
    from security.policy import TOOL_LEVEL, PermissionLevel
    assert TOOL_LEVEL["news_search"] is PermissionLevel.READ_ONLY
    chosen = select_tools("손흥민 최근 기사 있어?", [])
    assert "news_search" in chosen and "web_search" not in chosen      # 뉴스면 일반 검색은 안 보냄
    assert "web_search" in select_tools("아이유 신곡 검색해줘", [])


def test_intent_news():
    from tools.intents import assistant_intent
    assert assistant_intent("구글에 최신 뉴스 검색해서 가져와") == ("news_search", {"query": "주요 뉴스"})
    assert assistant_intent("현재 연예인 관련 기사도 가져와바") == ("news_search", {"query": "연예인"})
    assert assistant_intent("손흥민 기사 링크 줘") == ("news_search", {"query": "손흥민"})
    assert assistant_intent("반도체 수출 뉴스 알려줘") == ("news_search", {"query": "반도체 수출"})
    for other in ["택시 기사 아저씨한테 뭐라고 해?", "보고서 파일 찾아줘"]:
        hit = assistant_intent(other)
        assert hit is None or hit[0] != "news_search", other


def test_prompt_forbids_made_up_links():
    from llm.prompt_manager import TOOL_RULES
    assert "결과에 없는 주소를 만들거나" in TOOL_RULES and "news_search" in TOOL_RULES


def test_news_links_only_when_user_asks():
    """실측(12-15): 200자 링크 5개를 옮겨 쓰느라 답 51초 → 링크는 사용자가 달라고 할 때만."""
    from tools.web_info import NewsArgs, news_search, set_turn_text
    set_turn_text("연예 기사 가져와")
    r = news_search(NewsArgs(query="연예"), get=lambda u: NEWS_RSS)
    assert r.ok and "미디어 아트로 변신한 K팝 응원봉 (연합뉴스" in r.message
    assert "news.google.com/rss/articles" not in r.message and "url" not in r.data["news"][0]   # 모델에게도 안 감
    for asks in ["그 기사 링크 줘", "기사 주소 알려줘", "출처가 되는 기사 가져와바"]:
        set_turn_text(asks)
        assert "링크: https://news.google.com/rss/articles/CBMiAAA?oc=5" in news_search(NewsArgs(query="x"), get=lambda u: NEWS_RSS).message
    set_turn_text("")
