"""미디어 재생 제어 (FR-33, FR-42). 가상 미디어 키(SendInput).

키를 보냈다는 것만 알 수 있고 실제 재생 상태는 확인할 수 없으므로 verified=False ("보냈어요").
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable, Literal

from pydantic import Field

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec

VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
LABEL = {"play_pause": "재생/일시정지", "next": "다음 곡", "previous": "이전 곡", "stop": "정지"}


class MediaArgs(ToolArgs):
    action: Literal["play_pause", "next", "previous", "stop"] = Field(
        description="play_pause=재생·일시정지·다시 재생, next=다음 곡, previous=이전 곡, stop=정지")


def send_media_key(vk: int) -> bool:
    """SendInput으로 키 누름·뗌. 두 이벤트가 모두 들어가면 True."""
    KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, INPUT_KEYBOARD = 0x1, 0x2, 1

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    seq = (INPUT * 2)()
    for i, flags in enumerate((KEYEVENTF_EXTENDEDKEY, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)):
        seq[i].type = INPUT_KEYBOARD
        seq[i].u.ki = KEYBDINPUT(vk, 0, flags, 0, 0)
    sent = ctypes.windll.user32.SendInput(2, seq, ctypes.sizeof(INPUT))  # type: ignore[attr-defined]
    return sent == 2


def make_specs(sender: Callable[[int], bool] | None = None) -> list[ToolSpec]:
    send = sender or send_media_key

    def media_control(a: MediaArgs) -> ToolResult:
        try:
            ok = send(VK[a.action])
        except Exception as e:  # noqa: BLE001
            return ToolResult(False, True, f"미디어 키를 보내지 못했어요 ({type(e).__name__}).")
        if not ok:
            return ToolResult(False, True, "미디어 키 입력이 거부됐어요 (관리자 권한 창이 앞에 있으면 막힐 수 있어요).")
        return ToolResult(True, False, f"{LABEL[a.action]} 키를 보냈어요. 실제로 바뀌었는지는 확인할 수 없어요.",
                          {"action": a.action})

    return [ToolSpec("media_control", "지금 재생 중인 음악·동영상을 제어하는 미디어 키를 보낸다 (어떤 플레이어든 공통). "
                     "재생 상태를 확인하거나 되묻지 말고 바로 호출한다. "
                     "예: '다음 곡', '다음 곡 틀어 줘', '다음 노래', '노래 넘겨' → next / '이전 곡' → previous / "
                     "'일시정지', '멈춰', '다시 재생해 줘', '계속 틀어' → play_pause / '정지' → stop",
                     MediaArgs, RiskLevel.LOW, media_control, 3)]
