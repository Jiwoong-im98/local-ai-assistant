"""Tool 호출 하나를 안전하게 처리한다 (spec §6.1, TRD §6.2).

등록 확인 → 인자 검증 → 승인 → 시간 제한 실행 → 결과 검증 → 이력 기록.
어느 단계에서 막혀도 예외 대신 ToolOutcome을 돌려주고, 모든 호출을 기록한다.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from agent.schemas import Outcome, ToolOutcome, ToolResult
from agent.tool_registry import ToolRegistry
from database.db import now_iso
from security.permission_manager import PermissionManager
from security.validator import ArgumentError, validate_args

log = logging.getLogger(__name__)


def _run_with_timeout(fn: Callable[[], Any], timeout_s: float) -> tuple[str, Any]:
    """('ok', 값) | ('error', 예외) | ('timeout', None). 시간 초과 스레드는 데몬으로 버린다."""
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=target, name="tool", daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        return "timeout", None
    return ("error", box["e"]) if "e" in box else ("ok", box.get("v"))


class ToolRouter:
    def __init__(self, registry: ToolRegistry, permissions: PermissionManager, history=None,
                 conversation_id: Callable[[], int | None] | None = None) -> None:
        self.registry = registry
        self.permissions = permissions
        self.history = history  # TaskHistoryRepository | None
        self._conversation_id = conversation_id or (lambda: None)

    def execute(self, name: str, raw_args: Any, cancel: threading.Event | None = None) -> ToolOutcome:
        started_at, t0 = now_iso(), time.perf_counter()
        out = self._execute(name, raw_args, cancel)
        out.duration_ms = (time.perf_counter() - t0) * 1000
        self._record(out, started_at)
        # 결과 문장은 남기지 않는다: 문서 발췌·클립보드·화면 글자·검색 결과가 들어 있다 (12-15 로그에서 자기소개서 문장 발견).
        # 내용은 이 PC의 DB(task_history)에만 둔다.
        log.info("Tool %s → %s (%.0fms, %d자)", out.tool_name, out.outcome.value, out.duration_ms, len(out.message or ""))
        return out

    def skip(self, name: str, raw_args: Any, message: str) -> ToolOutcome:
        """실행하지 않고 '중단'으로 기록만 한다 (앞 단계 거부, 반복 호출 등)."""
        spec = self.registry.get(name)
        out = ToolOutcome(name, raw_args, Outcome.CANCELLED, message, risk=spec.risk if spec else None)
        self._record(out, now_iso())
        return out

    def _execute(self, name: str, raw_args: Any, cancel: threading.Event | None) -> ToolOutcome:
        spec = self.registry.get(name)
        if spec is None:
            return ToolOutcome(name, raw_args, Outcome.UNKNOWN_TOOL,
                               f"'{name}'은(는) 등록되지 않은 기능이라 실행하지 않았어요.")
        try:
            args = validate_args(spec, raw_args)
        except ArgumentError as e:
            return ToolOutcome(name, raw_args, Outcome.INVALID_ARGS, f"인자가 올바르지 않아 실행하지 않았어요: {e.message}",
                               risk=spec.risk)
        risk = self.permissions.effective_risk(name, spec.risk)
        base = dict(tool_name=name, raw_args=raw_args, risk=risk, args=args.model_dump(mode="json"))
        if cancel is not None and cancel.is_set():
            return ToolOutcome(**base, outcome=Outcome.CANCELLED, message="중단해서 실행하지 않았어요.")

        approved: bool | None = None
        if risk.needs_approval:
            decision = self.permissions.request(name, risk, spec.describe(args), cancel)
            approved = decision.approved
            if not decision.approved:
                why = {"거부": "사용자가 승인하지 않아", "시간 초과": "승인 응답이 없어",
                       "중단": "사용자가 중단해서"}.get(decision.reason, "승인을 받을 수 없어")
                return ToolOutcome(**base, outcome=Outcome.DENIED, approved=False,
                                   message=f"{why} 취소했어요. 실행하지 않았어요.")
        if cancel is not None and cancel.is_set():
            return ToolOutcome(**base, outcome=Outcome.CANCELLED, approved=approved,
                               message="중단해서 실행하지 않았어요.")

        status, value = _run_with_timeout(lambda: spec.handler(args), spec.timeout_s)
        if status == "timeout":
            return ToolOutcome(**base, outcome=Outcome.TIMEOUT, approved=approved,
                               message=f"{spec.timeout_s:g}초 안에 끝나지 않았어요. 결과를 확인할 수 없어요.")
        if status == "error":
            log.warning("Tool %s 예외", name, exc_info=value)
            return ToolOutcome(**base, outcome=Outcome.ERROR, approved=approved,
                               message=f"실행 중 오류가 났어요 ({type(value).__name__}).")
        if not isinstance(value, ToolResult):
            return ToolOutcome(**base, outcome=Outcome.ERROR, approved=approved,
                               message="기능이 올바른 결과를 돌려주지 않았어요.")
        # 결과 검증 (FR-24): ok와 verified가 모두 참일 때만 성공
        if not value.ok:
            outcome = Outcome.FAILED
        elif not value.verified:
            outcome = Outcome.UNVERIFIED
        else:
            outcome = Outcome.SUCCESS
        return ToolOutcome(**base, outcome=outcome, approved=approved, message=value.message, data=value.data)

    def _record(self, out: ToolOutcome, started_at: str) -> None:
        if self.history is None:
            return
        try:
            self.history.add(tool_name=out.tool_name, args=out.args if out.args is not None else out.raw_args,
                             outcome=out.outcome.value, ok=out.outcome in (Outcome.SUCCESS, Outcome.UNVERIFIED),
                             verified=out.outcome is Outcome.SUCCESS, message=out.message,
                             risk=out.risk.value if out.risk else None, approved=out.approved,
                             conversation_id=self._conversation_id(), duration_ms=out.duration_ms,
                             started_at=started_at)
        except Exception:  # noqa: BLE001 - 기록 실패가 응답을 막지 않게
            log.exception("task_history 기록 실패")
