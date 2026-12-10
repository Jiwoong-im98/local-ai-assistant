"""Tool 정의와 실행 결과 형식 (TRD §6.1)."""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict


class RiskLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def needs_approval(self) -> bool:
        return self is not RiskLevel.LOW

    @property
    def label(self) -> str:
        return {"low": "낮음", "medium": "중간", "high": "높음"}[self.value]


class ToolArgs(BaseModel):
    """모든 Tool 인자 모델의 부모. 정의에 없는 인자는 거부한다 (FR-22)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(ToolArgs):
    pass


@dataclass
class ToolResult:
    ok: bool
    verified: bool       # 실제 결과를 다시 확인했는가 (FR-24)
    message: str         # 사용자에게 보여줄 한국어 요약
    data: dict[str, Any] | None = None


_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str                       # LLM에 보여줄 설명
    args_model: type[ToolArgs]
    risk: RiskLevel
    handler: Callable[[Any], ToolResult]   # 검증된 args_model 인스턴스를 받는다
    timeout_s: float = 10.0
    summary: Callable[[Any], str] | None = None  # 승인 요청 문구 ("파일 a를 b로 복사")

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise ValueError(f"Tool 이름은 snake_case여야 합니다: {self.name!r}")
        if not issubclass(self.args_model, ToolArgs):
            raise TypeError(f"{self.name}: args_model은 ToolArgs를 상속해야 합니다")
        if self.timeout_s <= 0:
            raise ValueError(f"{self.name}: timeout_s는 0보다 커야 합니다")

    def describe(self, args: Any) -> str:
        if self.summary is not None:
            return self.summary(args)
        shown = ", ".join(f"{k}={v!r}" for k, v in args.model_dump().items())
        return f"{self.name}({shown})"


class Outcome(str, enum.Enum):
    """Tool 호출 하나의 최종 처리 결과 (task_history.outcome)."""

    SUCCESS = "success"            # 실행됨, ok=True, verified=True
    UNVERIFIED = "unverified"      # 실행됨, ok=True 이지만 결과 확인 불가
    FAILED = "failed"              # 실행됨, ok=False
    ERROR = "error"                # 실행 중 예외
    TIMEOUT = "timeout"
    UNKNOWN_TOOL = "unknown_tool"  # 미등록 → 실행 안 함
    INVALID_ARGS = "invalid_args"  # 인자 검증 실패 → 실행 안 함
    DENIED = "denied"              # 승인 거부·시간 초과 → 실행 안 함
    CANCELLED = "cancelled"        # 사용자가 중단 → 실행 안 함

    @property
    def executed(self) -> bool:
        return self in (Outcome.SUCCESS, Outcome.UNVERIFIED, Outcome.FAILED, Outcome.ERROR, Outcome.TIMEOUT)


@dataclass
class ToolOutcome:
    """라우터가 돌려주는 호출 하나의 결과. LLM에는 to_llm_content()만 전달한다."""

    tool_name: str
    raw_args: Any
    outcome: Outcome
    message: str
    risk: RiskLevel | None = None
    approved: bool | None = None
    data: dict[str, Any] | None = None
    duration_ms: float = 0.0
    args: dict[str, Any] | None = field(default=None)  # 검증된 인자

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.SUCCESS

    def to_llm_content(self) -> str:
        """LLM에 넘길 결과 (데이터로만 취급하도록 시스템 프롬프트에 명시)."""
        import json
        payload: dict[str, Any] = {"tool": self.tool_name, "status": self.outcome.value,
                                   "executed": self.outcome.executed, "message": self.message}
        if self.data:
            payload["data"] = self.data
        return json.dumps(payload, ensure_ascii=False, default=str)
