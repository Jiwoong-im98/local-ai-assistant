"""사전 작성된 Python Tool 모음 (spec §6: LLM은 고르기만 하고 실행은 이 코드가 한다)."""
from __future__ import annotations

import logging

from agent.schemas import ToolSpec
from agent.tool_registry import ToolRegistry
from security.allowlist import Allowlist
from security.policy import DEFAULT_LEVEL, PermissionLevel, allowed

log = logging.getLogger(__name__)


def all_specs(allow: Allowlist | None = None, *, process_ops=None, volume_backend=None, media_sender=None,
              url_opener=None, song_finder=None, timers=None, clipboard=None, ocr=None, ocr_review=None,
              http_get=None, weather_city: str = "서울", documents=None) -> list[ToolSpec]:
    """만들 수 있는 모든 Tool (권한 단계 필터 전). 백엔드는 테스트에서 가짜로 바꾼다.

    song_finder: 유튜브 곡 찾기. 실제 브라우저를 쓸 때(url_opener 없음)만 기본으로 인터넷 검색을 켠다 →
    가짜 브라우저를 쓰는 테스트는 인터넷에 접속하지 않는다.
    http_get도 같다: 실제 브라우저일 때만 진짜 인터넷 (날씨·웹 검색). 테스트는 가짜를 넘기거나 오프라인 함수.
    timers: TimerManager (앱이 만들어 알림을 받는다). 없으면 화면에 알릴 곳 없이 로그만 남는 관리자.
    clipboard: (get_text, set_text). ocr: 글자를 돌려주는 함수 (테스트용).
    documents: 내 문서 색인 (memory.doc_index.DocIndex). 없으면 search_documents를 만들지 않는다.
    """
    from tools import (browser, desktop, doc_search, file_manager, media, screen_ocr, system, system_tools,
                       volume, web_info, youtube_search)
    real = url_opener is None
    if song_finder is None and real:
        song_finder = youtube_search.find_song
    if http_get is None and not real:
        def http_get(url: str) -> str:
            raise OSError("테스트: 인터넷 사용 안 함")
    if timers is None:
        timers = desktop.TimerManager()
    clip = desktop.make_clipboard_specs(*clipboard) if clipboard else desktop.make_clipboard_specs()
    if ocr is None and not real:
        def ocr() -> str:
            raise RuntimeError("테스트: 화면 읽기 안 함")

    allow = allow if allow is not None else Allowlist.default()
    return [*system_tools.SPECS, *system.make_specs(allow, process_ops), *volume.make_specs(volume_backend),
            *media.make_specs(media_sender), *file_manager.make_specs(allow, documents is not None), *browser.make_specs(url_opener, song_finder),
            *desktop.SYSTEM_SPECS, *clip, *desktop.make_timer_specs(timers),
            *web_info.make_specs(weather_city, http_get), *screen_ocr.make_specs(ocr, ocr_review),
            *doc_search.make_specs(documents)]


def build_default_registry(allow: Allowlist | None = None, level: PermissionLevel = DEFAULT_LEVEL,
                           **backends) -> ToolRegistry:
    """권한 단계 이하의 Tool만 등록한다. 더 깊은 Tool은 LLM에 보이지 않고 호출해도 '미등록'으로 거부된다."""
    registry = ToolRegistry()
    skipped = []
    for spec in all_specs(allow, **backends):
        if allowed(spec.name, level):
            registry.register(spec)
        else:
            skipped.append(spec.name)
    log.info("권한 단계 %d(%s): 도구 %d개 등록, 제외 %s", level, level.label, len(registry), skipped)
    return registry
