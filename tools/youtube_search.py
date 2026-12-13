"""유튜브 검색으로 '원곡'을 골라 YouTube Music 재생 주소를 만든다 (open_youtube_music 보조).

YouTube Music 자체 검색은 로그인하지 않은 프로그램에는 곡 결과를 주지 않는다 (실측 2026-12-10: 곡 필터 0건,
전체 검색은 노래방·에피소드만). 그래서 youtube.com 검색 결과 페이지의 데이터(ytInitialData)에서 영상 목록을 읽고,
공식 채널·공식 MV/오디오는 높게, 노래방·커버·리믹스·모음은 낮게 점수를 매겨 고른다.
고른 영상은 music.youtube.com/watch?v=… 로 열면 YouTube Music에서 보통 바로 재생된다.

비공식 방식이라 유튜브 페이지 구조가 바뀌면 실패할 수 있다 → 호출한 쪽이 검색 화면 열기로 대신한다.
로그에는 검색어·제목을 남기지 않는다.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_INITIAL = re.compile(r"var ytInitialData = (\{.*?\});</script>", re.S)
BAD = re.compile(r"노래방|karaoke|\bMR\b|\binst\b|반주|cover|커버|remix|리믹스|가사|lyric|1\s*시간|1\s*hour|playlist|"
                 r"플레이리스트|모음|reaction|리액션|강좌|lesson|tutorial|piano ver|피아노|guitar|sped up|slowed|"
                 r"\b8d\b|nightcore|직캠|fancam|교차편집|tab\b", re.I)
GOOD_TITLE = re.compile(r"official|\bMV\b|M/V|audio|뮤직비디오|music video", re.I)
LIVE = re.compile(r"\blive\b|라이브|무대|stage|performance|콘서트|concert|@ |got talent|show!|인기가요|엠카|뮤직뱅크|music bank|choreograph|dance practice|안무|teaser|티저|behind|비하인드|ver\)|ver\.|버전|shorts", re.I)
NOT_MUSIC = re.compile(r"노래방|karaoke|\bMR\b|반주|강좌|lesson|tutorial|reaction|리액션", re.I)


@dataclass(frozen=True)
class Candidate:
    video_id: str
    title: str
    channel: str
    seconds: int
    official_artist: bool = False
    verified: bool = False


def _seconds(text: str) -> int:
    total = 0
    for part in (text or "").split(":"):
        if not part.isdigit():
            return 0
        total = total * 60 + int(part)
    return total


def parse_results(html: str) -> list[Candidate]:
    """youtube.com 검색 결과 HTML → 영상 후보 (위에서부터 순서대로)."""
    m = _INITIAL.search(html)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []
    out: list[Candidate] = []

    def walk(o) -> None:
        if isinstance(o, dict):
            v = o.get("videoRenderer")
            if isinstance(v, dict) and VIDEO_ID.match(str(v.get("videoId", ""))):
                badges = json.dumps(v.get("ownerBadges", []))
                out.append(Candidate(
                    video_id=v["videoId"],
                    title="".join(r.get("text", "") for r in v.get("title", {}).get("runs", [])),
                    channel="".join(r.get("text", "") for r in v.get("ownerText", {}).get("runs", [])),
                    seconds=_seconds(v.get("lengthText", {}).get("simpleText", "")),
                    official_artist="OFFICIAL_ARTIST" in badges or "VERIFIED_ARTIST" in badges,
                    verified="VERIFIED" in badges))
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(data)
    return out


def score(c: Candidate, query: str, rank: int) -> float:
    s = -0.3 * rank
    if BAD.search(c.title):
        s -= 10
    if c.official_artist:
        s += 6
    elif c.verified:
        s += 2
    if c.channel.endswith("Topic") or "official" in c.channel.lower():
        s += 4
    if GOOD_TITLE.search(c.title):
        s += 2
    if LIVE.search(c.title):     # 원곡(MV·음원)보다 방송·공연 영상은 뒤로
        s -= 3
    words = [w for w in query.lower().split() if len(w) > 1]
    s += sum(1 for w in words if w in c.title.lower() or w in c.channel.lower())
    if c.seconds == 0 or c.seconds > 600:   # 라이브 중계·1시간짜리
        s -= 6
    return s


MIN_SCORE = 2.0


def pick(cands: list[Candidate], query: str) -> Candidate | None:
    """원곡으로 보이는 것을 고른다. 마땅한 곡이 없으면 None (→ 검색 화면)."""
    if not cands:
        return None
    best_score, best = max(((score(c, query, i), c) for i, c in enumerate(cands)), key=lambda x: x[0])
    # 원곡으로 볼 만한 것이 없으면(엉뚱한 영상이 1위인 경우 실측: 'LOVE ME BAEK … AI BL DRAMA')
    # 아무거나 틀지 않고 검색 화면으로 돌린다
    return best if best_score >= MIN_SCORE else None


def search(query: str, timeout: float = 4.0) -> list[Candidate]:
    """youtube.com 검색 (계정·쿠키 없이). 실패하면 예외 → 호출한 쪽이 검색 화면으로 대신."""
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query, "hl": "ko", "gl": "KR"})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "ko-KR,ko"})
    cands: list[Candidate] = []
    for _ in range(2):   # 가끔 결과 없는 다른 형태의 페이지가 와서 한 번 더 (실측)
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - 고정된 https 주소
            html = r.read(3_000_000).decode("utf-8", "replace")
        cands = parse_results(html)
        if cands:
            break
    log.info("유튜브 검색 후보 %d개", len(cands))
    return cands


# ---------------------------------------------------------------- 음악 요청 문장 다루기

_PLAY_TAIL = re.compile(r"\s*(?:좀|한번|한 번)?\s*(?:틀어|들려|재생해|재생시켜|플레이해)\s*"
                        r"(?:줘|줄래|주세요|줘요|봐|봐요|주라|줄래요)?\s*[.!?~]*\s*$")
_WAKE_HEAD = re.compile(r"^\s*(?:고라|구라|코라|골라)야?[\s,.!~]+")
_PLACE = re.compile(r"(?:구글\s*)?(?:크롬|chrome|브라우저|유튜브\s*뮤직|youtube\s*music|유튜브|youtube)"
                    r"\s*(?:에서|으로|로|을|를|에)?\s*(?:켜서|켜고|열어서|열고|틀고|틀어서|들어가서)?\s*", re.I)
_STEPS = re.compile(r"\s*(?:일단|먼저|그리고|그 다음에?|다음에)\s*|\s*(?:검색(?:을)?\s*(?:해서|하고|한 다음)?)\s*")
_GENERIC = {"", "노래", "음악", "노래 하나", "음악 하나", "노래 좀", "음악 좀", "아무 노래나", "아무 음악이나", "곡"}
# 음악이 아닌 '틀어줘' (가전·영상)와 이미 나오는 곡 제어는 제외 → 모델·media_control에 맡김
_NOT_MUSIC = re.compile(r"에어컨|히터|난방|선풍기|보일러|\btv\b|티비|텔레비전|영화|드라마|넷플릭스|예능|뉴스|"
                        r"다시|이어서|다음\s*곡|이전\s*곡|멈|일시\s*정지|정지|볼륨|소리", re.I)


def music_query(text: str) -> str:
    """'고라야 유튜브 뮤직에서 아이유 밤편지 틀어줘' → '아이유 밤편지'. 곡을 특정하지 않으면 ''."""
    q = _WAKE_HEAD.sub("", text or "")
    q = _PLAY_TAIL.sub("", q)
    q = _PLACE.sub(" ", q)
    q = _STEPS.sub(" ", q)
    q = re.sub(r"\s+", " ", q).strip(" ,.!?~'\"")
    return "" if q in _GENERIC else q


def music_intent(text: str) -> tuple[str, dict] | None:
    """'○○ 틀어줘/들려줘/재생해줘'면 (도구, 인자). 모델이 도구를 고르지 못했을 때만 쓰는 보조 규칙."""
    t = (text or "").strip()
    if not t or len(t) > 120 or not _PLAY_TAIL.search(t):
        return None
    if _NOT_MUSIC.search(_PLAY_TAIL.sub("", t)):
        return None
    if re.fullmatch(r"\s*(?:(?:고라|구라)야?[\s,]*)?유튜브\s*(?:좀)?", _PLAY_TAIL.sub("", t)):
        return None    # '유튜브 틀어줘'는 유튜브(영상)인지 음악인지 모호 → 모델에 맡김
    return "open_youtube_music", {"query": music_query(t)}


def find_song(query: str, searcher=search) -> Candidate | None:
    return pick(searcher(query), query)
