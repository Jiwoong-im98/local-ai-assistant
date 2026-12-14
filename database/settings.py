"""사용자 설정 저장 (FR-50)과 도구별 제한 (spec §8 tool_permissions).

- 설정은 허용된 키만 저장·복원한다. 값이 잘못돼 있으면 무시하고 기본값을 쓴다 (손상된 DB가 실행을 막지 않게).
- 권한 단계·허용 폴더처럼 안전에 관한 값은 여기에 저장하지 않는다 (.env 전용, 사람이 직접 고침).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from database.db import Database, now_iso

log = logging.getLogger(__name__)

VOICES = tuple(f"{g}{i}" for g in "FM" for i in range(1, 6))
_MODEL_RE = re.compile(r"^[\w.\-:/]{1,100}$")


def _bool(v: str) -> bool:
    if v in ("1", "true"):
        return True
    if v in ("0", "false"):
        return False
    raise ValueError(v)


def _model(v: str) -> str:
    if not _MODEL_RE.match(v):
        raise ValueError(v)
    return v


def _voice(v: str) -> str:
    if v not in VOICES:
        raise ValueError(v)
    return v


def _geometry(v: str) -> str:
    if len(v) > 2000 or not re.fullmatch(r"[A-Za-z0-9+/=]*", v):
        raise ValueError("geometry")
    return v


def _mic(v: str) -> str:
    """입력 장치 이름. 빈 문자열 = Windows 기본 장치."""
    if len(v) > 200 or any(c in v for c in "\r\n\x00"):
        raise ValueError("mic")
    return v


# 저장 가능한 키와 검증 함수
SETTING_KEYS: dict[str, Callable[[str], Any]] = {
    "llm_model": _model,
    "tts_voice": _voice,
    "tts_for_text": _bool,
    "window_geometry": _geometry,   # QMainWindow.saveGeometry() base64
    "mic_device": _mic,             # 설정 탭에서 고른 마이크 (빈 값 = 기본 장치)
    "wake_word": _bool,             # "고라야"로 부르기 (계속 듣기, 기본 꺼짐)
    "frameless": _bool,             # HUD 테두리 없는 창 (기본 켜짐)
    "close_to_tray": _bool,         # X를 누르면 트레이로 숨기 (기본 켜짐)
}


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def set(self, key: str, value: Any) -> None:
        if key not in SETTING_KEYS:
            raise KeyError(f"저장할 수 없는 설정: {key}")
        text = ("1" if value else "0") if isinstance(value, bool) else str(value)
        SETTING_KEYS[key](text)  # 잘못된 값은 저장 전에 ValueError
        with self.db.transaction() as c:
            c.execute("INSERT INTO user_settings (key, value, updated_at) VALUES (?, ?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                      (key, text, now_iso()))

    def update(self, values: dict[str, Any]) -> None:
        for k, v in values.items():
            self.set(k, v)

    def load(self) -> dict[str, Any]:
        """저장된 설정 중 유효한 것만 (변환된 값으로) 돌려준다."""
        out: dict[str, Any] = {}
        for row in self.db.query("SELECT key, value FROM user_settings"):
            parse = SETTING_KEYS.get(row["key"])
            if parse is None:
                continue
            try:
                out[row["key"]] = parse(row["value"])
            except ValueError:
                log.warning("저장된 설정 무시 (값이 잘못됨): %s", row["key"])
        return out

    def get(self, key: str, default: Any = None) -> Any:
        return self.load().get(key, default)

    def clear(self) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM user_settings")


@dataclass(frozen=True)
class ToolPermission:
    tool_name: str
    enabled: bool
    always_ask: bool


class ToolPermissionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def all(self) -> dict[str, ToolPermission]:
        return {r["tool_name"]: ToolPermission(r["tool_name"], bool(r["enabled"]), bool(r["always_ask"]))
                for r in self.db.query("SELECT tool_name, enabled, always_ask FROM tool_permissions")}

    def set(self, tool_name: str, *, enabled: bool, always_ask: bool) -> None:
        with self.db.transaction() as c:
            if enabled and not always_ask:  # 기본값이면 행을 지운다
                c.execute("DELETE FROM tool_permissions WHERE tool_name = ?", (tool_name,))
            else:
                c.execute("INSERT INTO tool_permissions (tool_name, enabled, always_ask, updated_at) "
                          "VALUES (?, ?, ?, ?) ON CONFLICT(tool_name) DO UPDATE SET enabled=excluded.enabled, "
                          "always_ask=excluded.always_ask, updated_at=excluded.updated_at",
                          (tool_name, int(enabled), int(always_ask), now_iso()))
