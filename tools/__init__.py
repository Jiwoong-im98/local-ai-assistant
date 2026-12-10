"""사전 작성된 Python Tool 모음 (spec §6: LLM은 고르기만 하고 실행은 이 코드가 한다)."""
from __future__ import annotations

import logging

from agent.schemas import ToolSpec
from agent.tool_registry import ToolRegistry
from security.allowlist import Allowlist
from security.policy import DEFAULT_LEVEL, PermissionLevel, allowed

log = logging.getLogger(__name__)


def all_specs(allow: Allowlist | None = None, *, process_ops=None, volume_backend=None, media_sender=None,
              url_opener=None, song_finder=None) -> list[ToolSpec]:
    """만들 수 있는 모든 Tool (권한 단계 필터 전). 백엔드는 테스트에서 가짜로 바꾼다.

    song_finder: 유튜브 곡 찾기. 실제 브라우저를 쓸 때(url_opener 없음)만 기본으로 인터넷 검색을 켠다 →
    가짜 브라우저를 쓰는 테스트는 인터넷에 접속하지 않는다.
    """
    from tools import browser, file_manager, media, system, system_tools, volume, youtube_search
    if song_finder is None and url_opener is None:
        song_finder = youtube_search.find_song

    allow = allow if allow is not None else Allowlist.default()
    return [*system_tools.SPECS, *system.make_specs(allow, process_ops), *volume.make_specs(volume_backend),
            *media.make_specs(media_sender), *file_manager.make_specs(allow), *browser.make_specs(url_opener, song_finder)]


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
