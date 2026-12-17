"""인터넷 조회 Tool: 웹 검색(DuckDuckGo), 뉴스(Google 뉴스 RSS), 날씨(Open-Meteo). 모두 계정·API 키 없음.

- 검색어·도시 이름이 인터넷으로 나간다 (로컬 우선 원칙의 예외). 설정 탭 '도구별 제한'에서 끌 수 있다.
- 검색 결과는 남이 쓴 글이라 '데이터'일 뿐이다. 그 안의 지시는 따르지 않는다 (TOOL_RULES).
- 결과를 받아 오면 verified=True (unverified면 모델이 "확인 못 했다"고 답함, 12-15). 정확성 주의는 결과 글에 둔다.
"""
from __future__ import annotations

import html as html_lib
import json
import logging
import re
import time
import urllib.parse
import urllib.request
from typing import Callable, Literal

from pydantic import Field

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"


def http_get(url: str, timeout: float = 6.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - 고정된 https 주소만
        return r.read(2_000_000).decode("utf-8", "replace")


# ---------------------------------------------------------------- 웹 검색

def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<.*?>", "", s))).strip()


def parse_ddg(page: str, limit: int = 5) -> list[dict]:
    out = []
    for block in re.findall(r'<div class="result results_links.*?(?=<div class="result results_links|$)', page, re.S):
        title = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not title:
            continue
        href = html_lib.unescape(title.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
        url = q.get("uddg", [href])[0]                       # DDG 중계 주소 → 실제 주소
        if "duckduckgo.com/y.js" in url:                       # 광고
            continue
        snippet = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        out.append({"title": _clean(title.group(2))[:120], "url": url[:300],
                    "snippet": _clean(snippet.group(1))[:300] if snippet else ""})
        if len(out) >= limit:
            break
    return out


def site(url: str) -> str:
    """https://www.news.example.com/a → news.example.com (대화창·답변에 출처로 보여 줄 이름)."""
    host = urllib.parse.urlsplit(url).hostname or url
    return host[4:] if host.startswith("www.") else host


class SearchArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=200, description="검색어")


def web_search(a: SearchArgs, get: Callable[[str], str] = http_get) -> ToolResult:
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": a.query, "kl": "kr-kr"})
    try:
        results = parse_ddg(get(url))
    except Exception as e:  # noqa: BLE001
        return ToolResult(False, True, f"인터넷 검색을 하지 못했어요 ({type(e).__name__}). 인터넷 연결을 확인해 주세요.")
    log.info("웹 검색 결과 %d개", len(results))     # 검색어는 남기지 않음
    if not results:
        return ToolResult(False, True, "검색 결과를 가져오지 못했어요. 잠시 뒤 다시 해 주세요.")
    lines = [f"{i}. {r['title']} — {r['snippet']} (출처: {site(r['url'])})" for i, r in enumerate(results, 1)]
    # verified=True: 결과를 실제로 받아 왔다. 'unverified'로 두면 모델이 '확인 못 했다'고 답한다 (12-15 날씨 실사용).
    # 내용의 정확성 주의는 결과 글에 둔다.
    return ToolResult(True, True, "웹 검색 결과 (남이 쓴 글이라 틀릴 수 있음):\n" + "\n".join(lines),
                      {"results": results})


# ---------------------------------------------------------------- 뉴스 (Google 뉴스 RSS)
# 웹 검색(DuckDuckGo)은 언론사 '목록 페이지'만 돌려줘서 기사 주소가 없다 → 모델이 주소를 지어냄 (12-15 실사용).
# Google 뉴스 RSS는 기사마다 제목·언론사·날짜·링크를 준다. 링크는 news.google.com을 거쳐 기사로 이동 (브라우저로 열면
# 실제 기사 도착, 12-15 확인). 키·계정 없음. 검색어가 Google로 나간다.

class NewsArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=200, description="뉴스 검색어 (예: '연예', '반도체 수출')")


GENERIC_NEWS = {"", "뉴스", "주요 뉴스", "최신 뉴스", "오늘 뉴스", "주요뉴스", "헤드라인", "속보"}
# 12-17 실사용: '오늘 주요 뉴스' → 검색어 '주요'로 검색해 '주요뉴스 모음' 글만 나옴. 이런 낱말만 남으면 주요 기사 목록으로
_NEWS_FILLER = re.compile(r"오늘(?:의)?|지금|현재|최신|최근|요즘|주요(?:한)?|핫한|많이\s*본|중요한|"
                          r"뉴스|기사|헤드라인|속보|소식|이슈|들|[?？.!,\s]")


def is_generic_news(query: str) -> bool:
    q = (query or "").strip()
    return q in GENERIC_NEWS or not _NEWS_FILLER.sub("", q)


def parse_news_rss(xml_text: str, limit: int = 5) -> list[dict]:
    import xml.etree.ElementTree as ET
    from datetime import timedelta, timezone
    from email.utils import parsedate_to_datetime
    root = ET.fromstring(xml_text)
    out: list[dict] = []
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()   # Google이 준 그대로 (12-15: 꼬리 ?oc=5를 떼고 준 링크에서 400 신고)
        if not link.startswith("https://"):
            continue
        src = it.find("source")
        source = (src.text or "").strip() if src is not None else ""
        title = (it.findtext("title") or "").strip()
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        date = ""
        try:
            d = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(timezone(timedelta(hours=9)))
            date = f"{d.year}년 {d.month}월 {d.day}일 {d.hour:02d}:{d.minute:02d}"
        except (TypeError, ValueError):
            pass
        out.append({"title": html_lib.unescape(title), "source": source, "date": date, "url": link})
        if len(out) >= limit:
            break
    return out


# 링크는 사용자가 이번 말에서 달라고 할 때만 붙인다 (12-15 실측: 200자 링크 5개를 옮겨 쓰느라 답이 51초).
# 모델이 정하는 인자로 두지 않고 사용자 말로 정한다 (4B 모델이 플래그를 빠뜨려도 링크 요청이 무시되지 않게).
LINK_REQUEST = re.compile(r"링크|주소|url|URL|원문|바로\s*가기|출처")
_turn = {"text": ""}


def set_turn_text(text: str) -> None:
    """Assistant가 턴마다 사용자 말을 알려 준다 (기억 도구의 begin_turn과 같은 방식)."""
    _turn["text"] = text or ""


def news_search(a: NewsArgs, get: Callable[[str], str] = http_get) -> ToolResult:
    region = {"hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    if is_generic_news(a.query):                 # '최신 뉴스' → 검색 대신 오늘 주요 기사 (검색하면 '주요뉴스 모음' 글만 나옴)
        url = "https://news.google.com/rss?" + urllib.parse.urlencode(region)
    else:
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": a.query + " when:7d", **region})
    items, err = None, None
    for attempt in range(2):                     # 실측(12-15): 가끔 한 번 HTTPError → 1초 뒤 다시 하면 됨
        try:
            items = parse_news_rss(get(url))
            break
        except Exception as e:  # noqa: BLE001
            err = e
            if attempt == 0:
                time.sleep(1.0)
    if items is None:
        return ToolResult(False, True, f"뉴스를 가져오지 못했어요 ({type(err).__name__}). 잠시 뒤 다시 해 주세요.")
    log.info("뉴스 검색 결과 %d개", len(items))     # 검색어는 남기지 않음
    if not items:
        return ToolResult(False, True, "최근 일주일 안에 그 주제의 뉴스를 찾지 못했어요.")
    if LINK_REQUEST.search(_turn["text"]):
        lines = [f"{i}. {n['title']} ({n['source']}, {n['date']})\n   링크: {n['url']}" for i, n in enumerate(items, 1)]
        return ToolResult(True, True, "뉴스 검색 결과 (Google 뉴스, 최근 7일):\n" + "\n".join(lines), {"news": items})
    lines = [f"{i}. {n['title']} ({n['source']}, {n['date']})" for i, n in enumerate(items, 1)]
    return ToolResult(True, True, "뉴스 검색 결과 (Google 뉴스, 최근 7일, 링크는 사용자가 달라고 하면 다시 검색해 붙임):\n"
                      + "\n".join(lines), {"news": [{k: v for k, v in n.items() if k != "url"} for n in items]})


# ---------------------------------------------------------------- 날씨

# 자주 쓰는 도시는 좌표를 직접 둔다 (Open-Meteo 지오코딩은 '서울'·'제주' 같은 한국어 짧은 이름을 못 찾음, 실측)
CITIES: dict[str, tuple[float, float]] = {
    "서울": (37.566, 126.978), "부산": (35.180, 129.076), "인천": (37.456, 126.705), "대구": (35.871, 128.602),
    "대전": (36.351, 127.385), "광주": (35.160, 126.851), "울산": (35.539, 129.311), "세종": (36.480, 127.289),
    "수원": (37.264, 127.029), "성남": (37.420, 127.127), "고양": (37.658, 126.832), "용인": (37.241, 127.178),
    "창원": (35.228, 128.681), "청주": (36.642, 127.489), "전주": (35.824, 127.148), "천안": (36.815, 127.114),
    "포항": (36.019, 129.343), "제주": (33.499, 126.531), "서귀포": (33.254, 126.560), "춘천": (37.881, 127.730),
    "강릉": (37.752, 128.876), "원주": (37.342, 127.920), "여수": (34.760, 127.662), "순천": (34.951, 127.487),
    "목포": (34.812, 126.392), "안동": (36.568, 128.729), "경주": (35.856, 129.225), "김해": (35.229, 128.889),
    "평택": (36.992, 127.113), "의정부": (37.738, 127.034), "파주": (37.760, 126.780), "김포": (37.615, 126.716),
    "안산": (37.322, 126.831), "안양": (37.394, 126.957), "부천": (37.503, 126.766), "화성": (37.199, 126.831),
    "남양주": (37.636, 127.216), "구미": (36.120, 128.344), "진주": (35.180, 128.108), "속초": (38.207, 128.592),
}
ALIASES = {"제주도": "제주", "서울시내": "서울", "세종시": "세종"}
_SUFFIX = re.compile(r"(특별자치시|특별자치도|특별시|광역시|시|군|구)$")

WEATHER_CODES = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개",
                 51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비", 61: "약한 비", 63: "비", 65: "강한 비",
                 66: "어는 비", 67: "어는 비", 71: "약한 눈", 73: "눈", 75: "많은 눈", 77: "싸락눈",
                 80: "소나기", 81: "소나기", 82: "강한 소나기", 85: "눈 소나기", 86: "눈 소나기",
                 95: "뇌우", 96: "우박 동반 뇌우", 99: "우박 동반 뇌우"}


def locate(city: str, get: Callable[[str], str] = http_get) -> tuple[str, float, float] | None:
    city = ALIASES.get(city.strip(), city.strip())
    name = _SUFFIX.sub("", city) or city
    if name in CITIES:
        return (name, *CITIES[name])
    for q in (city, name + "시", name):
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": q, "count": 5, "language": "ko"})
        res = json.loads(get(url)).get("results") or []
        if res:
            best = max(res, key=lambda r: r.get("population") or 0)
            return best.get("name", q), best["latitude"], best["longitude"]
    return None


class WeatherArgs(ToolArgs):
    city: str = Field(default="", max_length=40, description="도시 이름 (없으면 기본 도시)")
    day: Literal["today", "tomorrow"] = Field(default="today", description="오늘(today) 또는 내일(tomorrow)")


def make_weather(default_city: str = "서울", get: Callable[[str], str] = http_get):
    def get_weather(a: WeatherArgs) -> ToolResult:
        city = a.city or default_city
        try:
            loc = locate(city, get)
            if loc is None:
                return ToolResult(False, True, f"'{city}' 위치를 찾지 못했어요. 시 이름으로 말씀해 주세요.")
            name, lat, lon = loc
            url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
                "latitude": lat, "longitude": lon, "timezone": "Asia/Seoul", "forecast_days": 2,
                "current": "temperature_2m,apparent_temperature,weather_code,relative_humidity_2m,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
            w = json.loads(get(url))
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, True, f"날씨를 가져오지 못했어요 ({type(e).__name__}). 인터넷 연결을 확인해 주세요.")
        d = w["daily"]
        i = 0 if a.day == "today" else 1
        day_text = (f"{'오늘' if i == 0 else '내일'} {name}: {WEATHER_CODES.get(d['weather_code'][i], '알 수 없음')}, "
                    f"최저 {d['temperature_2m_min'][i]:.0f}° / 최고 {d['temperature_2m_max'][i]:.0f}°, "
                    f"강수 확률 {d['precipitation_probability_max'][i] or 0}%")
        if i == 0:
            c = w["current"]
            day_text += (f". 지금 {c['temperature_2m']:.0f}° (체감 {c['apparent_temperature']:.0f}°), "
                         f"{WEATHER_CODES.get(c['weather_code'], '')}, 습도 {c['relative_humidity_2m']}%, "
                         f"바람 {c['wind_speed_10m']:.0f}km/h")
        # 받아 온 예보 = 성공. 'unverified'면 모델이 "날씨를 받아올 수 없다"고 답함 (12-15 실사용 '현재 날씨')
        return ToolResult(True, True, day_text + " (Open-Meteo 예보)", {"city": name, "day": a.day})
    return get_weather


def make_specs(default_city: str = "서울", get: Callable[[str], str] | None = None) -> list[ToolSpec]:
    g = get or http_get
    return [
        ToolSpec("web_search", "인터넷에서 검색해 상위 결과 제목·요약을 가져온다. 모르는 사실·최근 일을 물을 때 사용 "
                 "(뉴스·기사는 news_search). 결과에 기사 주소는 없다. "
                 "검색어가 인터넷으로 나간다.", SearchArgs, RiskLevel.LOW, lambda a: web_search(a, g), 10),
        ToolSpec("news_search", "최근 뉴스 기사 검색 (기사 제목·언론사·날짜·기사 링크). 뉴스·기사·기사 링크를 물을 때 사용. "
                 "검색어가 인터넷(Google 뉴스)으로 나간다.", NewsArgs, RiskLevel.LOW, lambda a: news_search(a, g), 10),
        ToolSpec("get_weather", f"도시의 오늘·내일 날씨(기온·강수 확률). 도시를 말하지 않으면 {default_city}.",
                 WeatherArgs, RiskLevel.LOW, make_weather(default_city, g), 10),
    ]
