"""기본 브라우저로 웹 페이지 열기 (FR-36, FR-40).

http/https만 허용한다. 브라우저가 실제로 페이지를 띄웠는지는 알 수 없으므로 verified=False.
open_youtube_music은 곡을 찾으면 재생 화면(watch)을 열고, 못 찾으면 검색 화면을 연다 (tools/youtube_search.py).
"""
from __future__ import annotations

import logging
import webbrowser
from typing import Callable
from urllib.parse import quote_plus, urlsplit

from pydantic import Field, field_validator

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec
from tools.youtube_search import VIDEO_ID, music_query

log = logging.getLogger(__name__)

YTM = "https://music.youtube.com"


class UrlArgs(ToolArgs):
    url: str = Field(min_length=4, max_length=2000, description="열 웹 주소 (http:// 또는 https://)")

    @field_validator("url")
    @classmethod
    def http_only(cls, v: str) -> str:
        if "://" not in v and "." in v.split("/")[0] and " " not in v:
            v = "https://" + v  # "naver.com" 같은 입력 허용
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("http 또는 https 주소만 열 수 있어요")
        if parts.username or parts.password:
            raise ValueError("주소에 계정 정보를 넣을 수 없어요")
        return v


class MusicArgs(ToolArgs):
    query: str = Field(default="", max_length=200, description="검색할 곡·가수 (없으면 홈 화면)")


def make_specs(opener: Callable[[str], bool] | None = None, song_finder: Callable[[str], object] | None = None
               ) -> list[ToolSpec]:
    """song_finder(query) → Candidate|None. None이면 곡을 찾지 않고 검색 화면만 연다 (테스트·오프라인)."""
    open_ = opener or (lambda u: webbrowser.open(u, new=2))

    def _open(url: str, what: str) -> ToolResult:
        try:
            ok = open_(url)
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, True, f"브라우저를 열지 못했어요 ({type(e).__name__}).")
        if not ok:
            return ToolResult(False, True, "기본 브라우저를 찾지 못했어요.")
        return ToolResult(True, False, f"{what} 브라우저에 열기 요청을 보냈어요.", {"url": url})

    def open_url(a: UrlArgs) -> ToolResult:
        return _open(a.url, f"{urlsplit(a.url).netloc}을(를)")

    def open_youtube_music(a: MusicArgs) -> ToolResult:
        query = music_query(a.query)        # 모델이 '유튜브 뮤직 …', '고라야 …'를 그대로 넣는 경우 정리
        if not query:
            return _open(YTM, "YouTube Music을")
        song = None
        if song_finder is not None:
            try:
                song = song_finder(query)
            except Exception as e:  # noqa: BLE001 - 인터넷·페이지 구조 문제 → 검색 화면으로
                log.info("곡 찾기 실패 → 검색 화면 (%s)", type(e).__name__)
        vid = getattr(song, "video_id", "")
        if song is not None and VIDEO_ID.match(vid):
            r = _open(f"{YTM}/watch?v={vid}", f"YouTube Music에서 '{song.title}'({song.channel}) 재생 화면을")
            if r.ok:
                r.message += " 보통 바로 재생돼요. 안 나오면 재생 버튼을 눌러 주세요."
                r.data = {**(r.data or {}), "title": song.title, "channel": song.channel}
            return r
        r = _open(f"{YTM}/search?q={quote_plus(query)}", f"YouTube Music에서 '{query}' 검색 결과를")
        if r.ok:
            r.message += " 곡을 바로 찾지 못해서 검색 화면을 열었어요. 원하는 곡을 눌러 주세요."
        return r

    return [
        ToolSpec("open_url", "기본 브라우저로 웹 페이지를 연다 (http/https만).", UrlArgs, RiskLevel.LOW, open_url, 5),
        ToolSpec("open_youtube_music", "YouTube Music에서 노래를 튼다. query에 곡·가수·장르를 넣으면 그 곡을 찾아 재생 화면을 연다 "
                 "(못 찾으면 검색 화면). query가 없으면 홈 화면. 이미 나오는 곡의 일시정지·다음 곡은 media_control을 쓴다.",
                 MusicArgs, RiskLevel.LOW, open_youtube_music, 8),
    ]
