"""등록된 Tool 목록 (spec §6.2: 사전에 등록된 Tool만 실행)."""
from __future__ import annotations

from typing import Any

from agent.schemas import ToolSpec


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Pydantic 스키마의 $defs/$ref를 펼친다 (작은 모델이 $ref를 잘 못 읽는 경우 대비)."""
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(dict(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._disabled: set[str] = set()

    def register(self, spec: ToolSpec) -> ToolSpec:
        if spec.name in self._tools:
            raise ValueError(f"이미 등록된 Tool: {spec.name}")
        self._tools[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        """사용 가능한 Tool. 미등록이거나 꺼져 있으면 None."""
        if name in self._disabled:
            return None
        return self._tools.get(name)

    def set_enabled(self, name: str, enabled: bool) -> None:
        if name not in self._tools:
            raise KeyError(name)
        (self._disabled.discard if enabled else self._disabled.add)(name)

    def all_names(self) -> list[str]:
        """꺼진 것까지 포함한 등록된 도구 이름."""
        return list(self._tools)

    def spec(self, name: str) -> ToolSpec:
        """꺼져 있어도 정의를 돌려준다 (설정 화면용). 미등록이면 KeyError."""
        return self._tools[name]

    def names(self) -> list[str]:
        return [n for n in self._tools if n not in self._disabled]

    def specs(self) -> list[ToolSpec]:
        return [self._tools[n] for n in self.names()]

    def __len__(self) -> int:
        return len(self.names())

    def ollama_tools(self) -> list[dict[str, Any]]:
        """Ollama `tools=` 인자 형식 (OpenAI 함수 스키마 호환)."""
        out = []
        for spec in self.specs():
            params = _inline_refs(spec.args_model.model_json_schema())
            params.setdefault("properties", {})
            params.setdefault("required", [])
            params.pop("additionalProperties", None)
            out.append({"type": "function",
                        "function": {"name": spec.name, "description": spec.description,
                                     "parameters": params}})
        return out
