"""위험도별 사용자 승인 (FR-23, TRD §6.2).

medium 이상 Tool은 승인 콜백이 True를 돌려줄 때만 실행한다.
콜백이 없거나, 시간 안에 답하지 않거나, 오류가 나면 거부한다 (기본 거부).
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable

from agent.schemas import RiskLevel

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApprovalRequest:
    tool_name: str
    risk: RiskLevel
    summary: str          # 무엇을 하려는지 한국어 한 줄
    timeout_s: float


Approver = Callable[[ApprovalRequest], bool]


@dataclass(frozen=True)
class ApprovalDecision:
    approved: bool
    reason: str           # "승인" | "거부" | "시간 초과" | "승인 창구 없음" | "오류" | "중단"


class PermissionManager:
    def __init__(self, approver: Approver | None = None, timeout_s: float = 60.0,
                 risk_overrides: dict[str, RiskLevel] | None = None) -> None:
        self.approver = approver
        self.timeout_s = timeout_s
        self.risk_overrides = dict(risk_overrides or {})

    def effective_risk(self, tool_name: str, risk: RiskLevel) -> RiskLevel:
        """사용자 설정으로 위험도를 올릴 수는 있지만 낮출 수는 없다."""
        override = self.risk_overrides.get(tool_name)
        order = [RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH]
        if override is not None and order.index(override) > order.index(risk):
            return override
        return risk

    def request(self, tool_name: str, risk: RiskLevel, summary: str,
                cancel: threading.Event | None = None) -> ApprovalDecision:
        risk = self.effective_risk(tool_name, risk)
        if not risk.needs_approval:
            return ApprovalDecision(True, "승인 불필요")
        if self.approver is None:
            return ApprovalDecision(False, "승인 창구 없음")
        req = ApprovalRequest(tool_name, risk, summary, self.timeout_s)
        box: dict[str, object] = {}
        done = threading.Event()

        def ask() -> None:
            try:
                box["v"] = bool(self.approver(req))  # type: ignore[misc]
            except Exception as e:  # noqa: BLE001
                log.warning("승인 콜백 오류: %s", e)
                box["err"] = e
            finally:
                done.set()

        threading.Thread(target=ask, name="approval", daemon=True).start()
        waited = 0.0
        while not done.wait(0.1):
            waited += 0.1
            if cancel is not None and cancel.is_set():
                return ApprovalDecision(False, "중단")
            if waited >= self.timeout_s:
                return ApprovalDecision(False, "시간 초과")
        if "err" in box:
            return ApprovalDecision(False, "오류")
        return ApprovalDecision(bool(box.get("v")), "승인" if box.get("v") else "거부")
