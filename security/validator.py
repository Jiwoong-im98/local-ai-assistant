"""Tool 인자 검증 (spec §6.2: 모든 인자는 스키마로 검증)."""
from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from agent.schemas import ToolArgs, ToolSpec

_MAX_ARG_CHARS = 4000  # 비정상적으로 긴 인자 거부


class ArgumentError(ValueError):
    """검증 실패. message는 사용자·LLM에 보여줄 한국어 설명."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


_KO = {
    "missing": "필수 값이 없어요",
    "extra_forbidden": "알 수 없는 인자예요",
    "int_parsing": "정수여야 해요",
    "int_type": "정수여야 해요",
    "int_from_float": "정수여야 해요",
    "float_parsing": "숫자여야 해요",
    "string_type": "문자열이어야 해요",
    "bool_parsing": "참/거짓이어야 해요",
    "greater_than_equal": "값이 너무 작아요",
    "less_than_equal": "값이 너무 커요",
    "greater_than": "값이 너무 작아요",
    "less_than": "값이 너무 커요",
    "string_too_short": "너무 짧아요",
    "string_too_long": "너무 길어요",
    "literal_error": "허용되지 않은 값이에요",
    "enum": "허용되지 않은 값이에요",
}


def _describe(e: ValidationError) -> str:
    parts = []
    for err in e.errors():
        field = ".".join(str(x) for x in err.get("loc", ())) or "(전체)"
        reason = _KO.get(err.get("type", ""), err.get("msg", "잘못된 값"))
        ctx = err.get("ctx") or {}
        limit = next((ctx[k] for k in ("ge", "le", "gt", "lt", "expected") if k in ctx), None)
        parts.append(f"{field}: {reason}" + (f" ({limit})" if limit is not None else ""))
    return "; ".join(parts)


def coerce_raw_args(raw: Any) -> dict[str, Any]:
    """LLM이 보낸 원본 인자를 dict로. 문자열 JSON은 한 번만 해석한다."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        if len(raw) > _MAX_ARG_CHARS:
            raise ArgumentError("인자가 너무 길어요")
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ArgumentError("인자가 올바른 JSON이 아니에요") from e
    if not isinstance(raw, dict):
        raise ArgumentError("인자는 이름-값 객체여야 해요")
    if len(json.dumps(raw, ensure_ascii=False, default=str)) > _MAX_ARG_CHARS:
        raise ArgumentError("인자가 너무 길어요")
    return raw


def validate_args(spec: ToolSpec, raw: Any) -> ToolArgs:
    """원본 인자를 Tool의 Pydantic 모델로 검증한다. 실패하면 ArgumentError."""
    data = coerce_raw_args(raw)
    try:
        return spec.args_model.model_validate(data)
    except ValidationError as e:
        raise ArgumentError(_describe(e)) from e
