"""권한 단계 (사용자 요청 2026-12-10: "권한의 깊이"에 안전장치).

비서에게 넘기는 권한을 단계로 나누고, 설정한 단계보다 깊은 Tool은 **등록 자체를 하지 않는다**
(LLM에게 보이지도 않고, 호출해도 '미등록'으로 거부된다).

| 단계 | 이름 | 할 수 있는 일 | 승인 |
|---|---|---|---|
| 0 | 조회만 | 시각·볼륨·시스템 정보 확인, 허용 폴더 검색, 날씨·웹 검색(인터넷), 타이머 목록 | 없음 |
| 1 | 일상 제어 | + 허용 프로그램 실행, 볼륨·음소거, 미디어 키, 웹 페이지·YouTube Music 열기, 타이머·알람, 클립보드·내 문서 내용 검색(개인정보 가림) | 없음 |
| 2 | 파일·종료 (기본) | + 허용 폴더 안 파일 복사·이동, 허용 프로그램 창 닫기, 화면 글자 읽기(개인정보 가림) | 매번 필요 |
| 3 | 고위험 | + 삭제·덮어쓰기 등 (현재 해당 Tool 없음, 만들면 휴지통·승인 필수) | 매번 필요 |

어느 단계에서도 하지 않는 일 (코드로 막음):
- 임의 명령·코드 실행, 등록 안 된 프로그램 실행 (spec §6.2)
- 시스템 폴더(Windows, Program Files, ProgramData, AppData 등) 접근 — security/allowlist.py PROTECTED
- 실행 파일·시스템 파일(.exe, .dll, .sys, .bat, .ps1, .reg …) 복사·이동
- 파일 탐색기·시스템 프로세스 종료 (허용 목록의 closable 프로그램만)
"""
from __future__ import annotations

import enum


class PermissionLevel(enum.IntEnum):
    READ_ONLY = 0
    EVERYDAY = 1
    FILES = 2
    HIGH_RISK = 3

    @property
    def label(self) -> str:
        return ["조회만", "일상 제어", "파일·종료", "고위험"][self.value]


DEFAULT_LEVEL = PermissionLevel.FILES

# Tool 이름 → 필요한 최소 단계. 여기 없는 Tool은 HIGH_RISK로 본다 (기본 거부 방향).
TOOL_LEVEL: dict[str, PermissionLevel] = {
    "get_current_time": PermissionLevel.READ_ONLY,
    "get_volume": PermissionLevel.READ_ONLY,
    "search_files": PermissionLevel.READ_ONLY,
    "get_system_info": PermissionLevel.READ_ONLY,
    "get_weather": PermissionLevel.READ_ONLY,      # 도시 이름이 인터넷(Open-Meteo)으로 나감
    "web_search": PermissionLevel.READ_ONLY,       # 검색어가 인터넷(DuckDuckGo)으로 나감
    "news_search": PermissionLevel.READ_ONLY,      # 검색어가 인터넷(Google 뉴스)으로 나감
    "list_timers": PermissionLevel.READ_ONLY,
    "open_application": PermissionLevel.EVERYDAY,
    "set_volume": PermissionLevel.EVERYDAY,
    "change_volume": PermissionLevel.EVERYDAY,
    "set_mute": PermissionLevel.EVERYDAY,
    "media_control": PermissionLevel.EVERYDAY,
    "open_url": PermissionLevel.EVERYDAY,
    "open_youtube_music": PermissionLevel.EVERYDAY,
    "set_timer": PermissionLevel.EVERYDAY,
    "set_alarm": PermissionLevel.EVERYDAY,
    "cancel_timer": PermissionLevel.EVERYDAY,
    "read_clipboard": PermissionLevel.EVERYDAY,    # 개인정보 가린 뒤 넘김 (security/redact.py)
    "copy_to_clipboard": PermissionLevel.EVERYDAY,
    "search_documents": PermissionLevel.EVERYDAY,  # 허용 폴더 문서 '내용' 읽기 (읽기만, 개인정보 가림)
    "remember": PermissionLevel.EVERYDAY,          # 내 PC DB에 기억 한 줄 저장 (명시 요청 검사 있음, Phase 7)
    "copy_file": PermissionLevel.FILES,
    "move_file": PermissionLevel.FILES,
    "close_application": PermissionLevel.FILES,
    "read_screen_text": PermissionLevel.FILES,     # 화면 OCR: 매번 승인 + 개인정보 가림
}


def required_level(tool_name: str) -> PermissionLevel:
    return TOOL_LEVEL.get(tool_name, PermissionLevel.HIGH_RISK)


def allowed(tool_name: str, level: PermissionLevel) -> bool:
    return required_level(tool_name) <= level


def parse_level(value: int | str) -> PermissionLevel:
    try:
        return PermissionLevel(int(value))
    except (ValueError, TypeError) as e:
        raise ValueError(f"PERMISSION_LEVEL은 0~3이어야 합니다: {value!r}") from e


# 복사·이동하지 않는 확장자 (실행되거나 시스템 동작을 바꿀 수 있는 파일)
BLOCKED_EXTENSIONS = frozenset({
    ".exe", ".dll", ".sys", ".drv", ".msi", ".msp", ".com", ".scr", ".cpl", ".ocx",
    ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta",
    ".reg", ".inf", ".lnk", ".url",
})
