"""사전 작성된 Python Tool 모음 (spec §6: LLM은 고르기만 하고 실행은 이 코드가 한다)."""
from __future__ import annotations

from agent.tool_registry import ToolRegistry


def build_default_registry() -> ToolRegistry:
    """기본 Tool 등록. Phase 5에서 PC 제어 Tool이 여기에 추가된다."""
    from tools import system_tools

    registry = ToolRegistry()
    for spec in system_tools.SPECS:
        registry.register(spec)
    return registry
