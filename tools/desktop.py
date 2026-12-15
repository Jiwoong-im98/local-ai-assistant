"""생활 편의 Tool: 시스템 정보, 클립보드, 타이머·알람.

- 시스템 정보: 읽기만 (권한 0).
- 클립보드: 읽은 글은 개인정보를 가린 뒤 LLM에 넘긴다 (security/redact.py). 내용은 로그에 남기지 않는다.
- 타이머·알람: 프로그램 안에서만 동작한다 (Windows 작업 스케줄러에 등록하지 않음 → 끄면 사라짐).
  울리면 TimerManager.listeners 로 알린다 (GUI: 트레이 알림 + 고라 목소리, 콘솔: 출력).
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from pydantic import Field, field_validator, model_validator

from agent.schemas import NoArgs, RiskLevel, ToolArgs, ToolResult, ToolSpec
from security.redact import redact

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 시스템 정보


def _gpu() -> str | None:
    try:
        import pynvml
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        name = pynvml.nvmlDeviceGetName(h)
        name = name.decode() if isinstance(name, bytes) else name
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        return (f"GPU {name} 사용률 {pynvml.nvmlDeviceGetUtilizationRates(h).gpu}%, "
                f"VRAM 전체 {mem.total / 2**30:.0f}GB 중 {mem.used / 2**30:.1f}GB 사용, {pynvml.nvmlDeviceGetTemperature(h, 0)}°C")
    except Exception:  # noqa: BLE001
        return None


def get_system_info(_: NoArgs) -> ToolResult:
    import psutil
    vm = psutil.virtual_memory()
    parts = [f"CPU {psutil.cpu_percent(0.3):.0f}% ({psutil.cpu_count()}스레드)",
             f"메모리 전체 {vm.total / 2**30:.0f}GB 중 {vm.used / 2**30:.1f}GB 사용 ({vm.percent:.0f}%)"]   # '14.7/16GB'는 모델이 거꾸로 읽음 (실측)
    try:
        d = psutil.disk_usage("C:\\")
        parts.append(f"C 드라이브 전체 {d.total / 2**30:.0f}GB 중 {d.free / 2**30:.0f}GB 남음")
    except OSError:
        pass
    gpu = _gpu()
    if gpu:
        parts.append(gpu)
    bat = psutil.sensors_battery()
    if bat is not None:
        parts.append(f"배터리 {bat.percent:.0f}% ({'충전 중' if bat.power_plugged else '배터리 사용'})")
    up = timedelta(seconds=int(time.time() - psutil.boot_time()))
    parts.append(f"켜진 지 {up.days}일 {up.seconds // 3600}시간 {up.seconds % 3600 // 60}분")
    return ToolResult(True, True, ", ".join(parts))


# ---------------------------------------------------------------- 클립보드 (Win32, 다른 스레드에서도 안전)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32.OpenClipboard.argtypes = [wintypes.HWND]
_u32.GetClipboardData.restype = wintypes.HANDLE
_u32.GetClipboardData.argtypes = [wintypes.UINT]
_u32.SetClipboardData.restype = wintypes.HANDLE
_u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_k32.GlobalLock.restype = ctypes.c_void_p
_k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_k32.GlobalAlloc.restype = wintypes.HGLOBAL
_k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_k32.GlobalFree.argtypes = [wintypes.HGLOBAL]


def _open_clipboard() -> None:
    for _ in range(10):                      # 다른 프로그램이 잠깐 잡고 있을 수 있다
        if _u32.OpenClipboard(None):
            return
        time.sleep(0.05)
    raise OSError("클립보드를 열 수 없음")


def win_get_text() -> str | None:
    _open_clipboard()
    try:
        h = _u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = _k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else None
        finally:
            _k32.GlobalUnlock(h)
    finally:
        _u32.CloseClipboard()


def win_set_text(text: str) -> None:
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    h = _k32.GlobalAlloc(GMEM_MOVEABLE, size)
    if not h:
        raise OSError("메모리 할당 실패")
    p = _k32.GlobalLock(h)
    ctypes.memmove(p, data, size)
    _k32.GlobalUnlock(h)
    _open_clipboard()
    try:
        _u32.EmptyClipboard()
        if not _u32.SetClipboardData(CF_UNICODETEXT, h):
            _k32.GlobalFree(h)
            raise OSError("클립보드에 넣지 못함")
    finally:
        _u32.CloseClipboard()


MAX_CLIP = 3000


class CopyArgs(ToolArgs):
    text: str = Field(min_length=1, max_length=MAX_CLIP, description="클립보드에 넣을 글")


def make_clipboard_specs(get_text: Callable[[], str | None] = win_get_text,
                         set_text: Callable[[str], None] = win_set_text) -> list[ToolSpec]:
    def read_clipboard(_: NoArgs) -> ToolResult:
        try:
            text = get_text()
        except OSError as e:
            return ToolResult(False, True, f"클립보드를 읽지 못했어요 ({e}).")
        if not text or not text.strip():
            return ToolResult(False, True, "클립보드에 글이 없어요 (그림·파일만 있거나 비어 있음).")
        r = redact(text[:MAX_CLIP])
        cut = " (앞부분만)" if len(text) > MAX_CLIP else ""
        note = f" 개인정보로 보이는 {r.summary()}는 가렸어요." if r.total else ""
        log.info("클립보드 읽음: %d자, 가림 %d개", len(text), r.total)     # 내용은 남기지 않음
        return ToolResult(True, True, f"클립보드 내용{cut}:{note}\n{r.text}", {"redacted": r.counts})

    def copy_to_clipboard(a: CopyArgs) -> ToolResult:
        try:
            set_text(a.text)
            ok = get_text() == a.text
        except OSError as e:
            return ToolResult(False, True, f"클립보드에 넣지 못했어요 ({e}).")
        return ToolResult(ok, ok, f"클립보드에 {len(a.text)}자를 복사했어요." if ok else "복사했지만 확인이 안 돼요.")

    return [
        ToolSpec("read_clipboard", "클립보드(복사해 둔 글)를 읽는다. 개인정보는 가려서 준다. '복사한 거 요약해 줘' 같은 요청에 사용.",
                 NoArgs, RiskLevel.LOW, read_clipboard, 3),
        ToolSpec("copy_to_clipboard", "글을 클립보드에 복사한다 (Ctrl+V로 붙여 넣을 수 있게).",
                 CopyArgs, RiskLevel.LOW, copy_to_clipboard, 3),
    ]


# ---------------------------------------------------------------- 타이머·알람

MAX_TIMERS = 10
MAX_SECONDS = 24 * 3600


@dataclass
class Timer:
    id: int
    kind: str           # "타이머" | "알람"
    label: str
    due: datetime
    handle: threading.Timer | None = None

    def describe(self, now: datetime) -> str:
        left = max(0, int((self.due - now).total_seconds()))
        name = f"'{self.label}' " if self.label else ""
        return f"{self.id}번 {name}{self.kind} — {self.due:%H:%M:%S} (남은 시간 {_dur(left)})"


def _dur(sec: int) -> str:
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    out = (f"{h}시간 " if h else "") + (f"{m}분 " if m else "") + (f"{s}초" if s or not (h or m) else "")
    return out.strip()


class TimerManager:
    def __init__(self, now: Callable[[], datetime] = datetime.now, start: bool = True) -> None:
        self.now = now
        self.start = start                  # 테스트에서는 실제 threading.Timer를 띄우지 않는다
        self.timers: dict[int, Timer] = {}
        self.listeners: list[Callable[[str], None]] = []
        self._next = 1
        self._lock = threading.Lock()

    def add(self, kind: str, label: str, due: datetime) -> Timer:
        with self._lock:
            if len(self.timers) >= MAX_TIMERS:
                raise ValueError(f"타이머·알람은 {MAX_TIMERS}개까지만 둘 수 있어요.")
            t = Timer(self._next, kind, label, due)
            self._next += 1
            self.timers[t.id] = t
        if self.start:
            t.handle = threading.Timer(max(0.0, (due - self.now()).total_seconds()), self.fire, (t.id,))
            t.handle.daemon = True
            t.handle.start()
        log.info("%s %d번 설정 (%s)", kind, t.id, due.strftime("%H:%M:%S"))
        return t

    def fire(self, timer_id: int) -> None:
        with self._lock:
            t = self.timers.pop(timer_id, None)
        if t is None:
            return
        msg = (f"⏰ {t.label} 시간이에요!" if t.label else
               "⏰ 타이머가 끝났어요!" if t.kind == "타이머" else f"⏰ {t.due:%H시 %M분} 알람이에요!")
        log.info("%s %d번 울림", t.kind, t.id)
        for fn in list(self.listeners):
            try:
                fn(msg)
            except Exception:  # noqa: BLE001
                log.exception("타이머 알림 실패")

    def cancel(self, timer_id: int | None) -> list[Timer]:
        with self._lock:
            ids = list(self.timers) if timer_id is None else [timer_id] if timer_id in self.timers else []
            gone = [self.timers.pop(i) for i in ids]
        for t in gone:
            if t.handle is not None:
                t.handle.cancel()
        return gone

    def shutdown(self) -> None:
        self.cancel(None)


class TimerArgs(ToolArgs):
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=1440)
    seconds: int = Field(default=0, ge=0, le=86400)
    label: str = Field(default="", max_length=40, description="무엇을 위한 타이머인지 (예: 라면)")

    @model_validator(mode="after")
    def _range(self):
        total = self.hours * 3600 + self.minutes * 60 + self.seconds
        if not 1 <= total <= MAX_SECONDS:
            raise ValueError("타이머는 1초~24시간이어야 해요")
        return self


class AlarmArgs(ToolArgs):
    time: str = Field(description="울릴 시각, 24시간제 HH:MM (예: 07:30, 오후 3시 → 15:00)")
    label: str = Field(default="", max_length=40)

    @field_validator("time")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        try:
            datetime.strptime(v, "%H:%M")
        except ValueError as e:
            raise ValueError("시각은 HH:MM 형식이어야 해요") from e
        return v


class CancelArgs(ToolArgs):
    timer_id: int | None = Field(default=None, ge=1, description="끌 번호. 없으면 전부")


def make_timer_specs(mgr: TimerManager) -> list[ToolSpec]:
    def set_timer(a: TimerArgs) -> ToolResult:
        total = a.hours * 3600 + a.minutes * 60 + a.seconds
        try:
            t = mgr.add("타이머", a.label, mgr.now() + timedelta(seconds=total))
        except ValueError as e:
            return ToolResult(False, True, str(e))
        return ToolResult(True, True, f"{_dur(total)} 타이머를 맞췄어요 ({t.due:%H:%M:%S}, {t.id}번). 고라를 끄면 사라져요.",
                          {"id": t.id})

    def set_alarm(a: AlarmArgs) -> ToolResult:
        now = mgr.now()
        hh, mm = map(int, a.time.split(":"))
        due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        try:
            t = mgr.add("알람", a.label, due)
        except ValueError as e:
            return ToolResult(False, True, str(e))
        day = "오늘" if due.date() == now.date() else "내일"
        return ToolResult(True, True, f"{day} {due:%H시 %M분}에 알람을 맞췄어요 ({t.id}번). 고라를 끄면 사라져요.",
                          {"id": t.id})

    def list_timers(_: NoArgs) -> ToolResult:
        now = mgr.now()
        items = sorted(mgr.timers.values(), key=lambda t: t.due)
        if not items:
            return ToolResult(True, True, "맞춰 둔 타이머·알람이 없어요.")
        return ToolResult(True, True, "\n".join(t.describe(now) for t in items))

    def cancel_timer(a: CancelArgs) -> ToolResult:
        gone = mgr.cancel(a.timer_id)
        if not gone:
            return ToolResult(False, True, "끌 타이머·알람이 없어요." if a.timer_id is None
                              else f"{a.timer_id}번 타이머·알람이 없어요.")
        return ToolResult(True, True, f"{', '.join(f'{t.id}번' for t in gone)} {gone[0].kind if len(gone) == 1 else '타이머·알람'}을 껐어요.")

    return [
        ToolSpec("set_timer", "몇 분 뒤에 알려 주는 타이머 (예: '라면 3분 타이머').", TimerArgs, RiskLevel.LOW, set_timer, 2),
        ToolSpec("set_alarm", "정해진 시각에 알려 주는 알람 (24시간 안).", AlarmArgs, RiskLevel.LOW, set_alarm, 2),
        ToolSpec("list_timers", "맞춰 둔 타이머·알람 목록과 남은 시간 보기만 (끄지 않음).", NoArgs, RiskLevel.LOW, list_timers, 2),
        ToolSpec("cancel_timer", "타이머·알람 끄기·취소. 번호를 몰라도 목록을 먼저 볼 필요 없이 바로 부른다 (번호가 없으면 전부).", CancelArgs, RiskLevel.LOW, cancel_timer, 2),
    ]


SYSTEM_SPECS = [ToolSpec("get_system_info", "CPU·메모리·디스크·GPU·배터리 상태를 알려 준다.",
                         NoArgs, RiskLevel.LOW, get_system_info, 5)]
