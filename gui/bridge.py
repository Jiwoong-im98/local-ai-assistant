"""core ↔ Qt 연결 (TRD §8, spec §10).

- 무거운 작업(LLM·STT·TTS·Tool)은 워커 스레드에서 실행하고, 결과는 Signal로 메인 스레드에 전달한다.
- 워커는 Python threading 데몬 스레드. core가 이미 threading 기반이고, QRunnable 수명 문제
  (창을 닫은 뒤 끝난 작업이 Signal을 보내면 RuntimeError)를 피하기 위함.
- 주의: 메인 스레드에서 QTest.qWait()로 기다리면 GIL을 잡고 있어 워커(모델 로딩)가 굶는다 (ui-notes.md).
- core는 Qt를 모른다. 콜백(on_token 등)에서 Signal을 emit하면 Qt가 메인 스레드로 넘겨 준다.
- 승인 요청은 워커 스레드에서 Signal을 보내고 threading.Event로 답을 기다린다.
"""
from __future__ import annotations

import logging
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from llm.errors import AssistantError

log = logging.getLogger(__name__)


def _start(name: str, fn: Callable[[], Any], done: Callable[[Any, BaseException | None], None]) -> None:
    """fn을 데몬 워커 스레드에서 실행하고 done(결과, 예외)을 부른다 (done은 Signal emit만 한다)."""

    def run() -> None:
        try:
            result, err = fn(), None
        except BaseException as e:  # noqa: BLE001 - UI로 전달
            result, err = None, e
            if not isinstance(e, AssistantError):
                log.error("작업 오류\n%s", traceback.format_exc())
        try:
            done(result, err)
        except RuntimeError:  # 창이 이미 닫혀 Signal 대상이 사라짐
            log.debug("작업 결과를 받을 창이 없음 (%s)", name)

    threading.Thread(target=run, name=f"gui-{name}", daemon=True).start()


@dataclass
class PendingApproval:
    request: Any            # security.permission_manager.ApprovalRequest
    answer: bool | None = None
    event: threading.Event = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.event = threading.Event()

    def resolve(self, approved: bool) -> None:
        if not self.event.is_set():
            self.answer = approved
            self.event.set()


class Bridge(QObject):
    """GUI가 구독하는 Signal 모음. 모든 Signal은 메인 스레드에서 처리된다."""

    token = Signal(str)                  # 응답 조각
    turn_finished = Signal(object, object)  # (결과, 예외|None) — 결과: ChatResult 또는 VoiceTurn
    tool_outcome = Signal(object)        # agent.schemas.ToolOutcome
    transcript = Signal(str)             # 음성 인식 결과
    voice_state = Signal(str)            # VoiceState.value
    approval_requested = Signal(object)  # PendingApproval
    status = Signal(str)                 # 상태 표시줄 문구
    job_done = Signal(object, object, object)  # (tag, 결과, 예외) — 기타 백그라운드 작업
    wake_hit = Signal(object)            # voice.voice_manager.WakeHit — "고라야"로 불림
    wake_silent = Signal()               # 호출어 대기 중인 마이크에서 소리가 전혀 안 들어옴
    timer_fired = Signal(str)            # 타이머·알람이 울림 (TimerManager 스레드 → 메인 스레드)
    _turn_done = Signal(object, object)  # 내부: 워커 → 메인 스레드

    def __init__(self) -> None:
        super().__init__()
        self.cancel: threading.Event | None = None
        self.busy = False  # 메인 스레드에서만 바꾼다
        self._turn_done.connect(self._finish_turn)

    # ------------------------------------------------------------------ 실행

    def run_turn(self, fn: Callable[[threading.Event], Any]) -> bool:
        """대화 한 턴(fn(cancel))을 워커에서 실행. 이미 실행 중이면 False."""
        if self.busy:
            return False
        self.busy = True
        self.cancel = threading.Event()
        cancel = self.cancel

        _start("turn", lambda: fn(cancel), lambda r, e: self._turn_done.emit(r, e))
        return True

    def _finish_turn(self, result, err) -> None:
        """메인 스레드. busy를 풀고 나서 화면 처리를 알린다 (끝나기 전에 다음 요청이 들어오지 않게)."""
        self.busy = False
        self.turn_finished.emit(result, err)

    def run_job(self, tag: str, fn: Callable[[], Any]) -> None:
        """대화가 아닌 백그라운드 작업 (모델 목록·음성 준비 등). 끝나면 job_done(tag, ...)."""
        _start(tag, fn, lambda r, e: self.job_done.emit(tag, r, e))

    def request_cancel(self) -> None:
        if self.cancel is not None:
            self.cancel.set()

    # ------------------------------------------------------------------ 승인

    def approver(self, request) -> bool:
        """PermissionManager가 워커 스레드에서 부른다. 다이얼로그 답을 기다린다 (기본 거부)."""
        pending = PendingApproval(request)
        self.approval_requested.emit(pending)
        pending.event.wait(request.timeout_s + 1)
        return bool(pending.answer)


class LateApprover:
    """Assistant를 만들 때는 GUI가 아직 없으므로, 나중에 Bridge를 연결하는 승인 창구."""

    def __init__(self) -> None:
        self.bridge: Bridge | None = None

    def __call__(self, request) -> bool:
        if self.bridge is None:
            return False
        return self.bridge.approver(request)
