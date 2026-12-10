"""부작용 없는 시스템 정보 Tool (Phase 4 전체 흐름 시험용, spec 04 Process 5)."""
from __future__ import annotations

from datetime import datetime
from typing import Callable

from agent.schemas import NoArgs, RiskLevel, ToolResult, ToolSpec

_WEEKDAYS = "월화수목금토일"


def get_current_time(_: NoArgs, now: Callable[[], datetime] = datetime.now) -> ToolResult:
    t = now().astimezone()
    ampm = "오전" if t.hour < 12 else "오후"
    hour12 = t.hour % 12 or 12
    text = f"{t.year}년 {t.month}월 {t.day}일 {_WEEKDAYS[t.weekday()]}요일 {ampm} {hour12}시 {t.minute}분"
    # 시계를 직접 읽은 값이므로 결과 확인 완료(verified)로 본다
    return ToolResult(ok=True, verified=True, message=text,
                      data={"iso": t.isoformat(timespec="seconds"), "weekday": f"{_WEEKDAYS[t.weekday()]}요일"})


SPECS = [
    ToolSpec(name="get_current_time", description="현재 날짜, 요일, 시각을 알려준다. 사용자가 시간·날짜·요일을 물을 때 사용.",
             args_model=NoArgs, risk=RiskLevel.LOW, handler=get_current_time, timeout_s=2.0),
]
