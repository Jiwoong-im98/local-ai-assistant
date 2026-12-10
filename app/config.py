"""애플리케이션 설정. 우선순위: 환경변수 > .env > 기본값 (TRD §2)."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    ollama_host: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b-instruct-2507-q4_K_M"  # Phase 1 벤치마크 추천 (사람 확정 대기)
    llm_num_ctx: int = 4096
    llm_think: bool = False
    llm_temperature: float = 0.7
    llm_keep_alive: str = "30m"
    llm_connect_timeout_s: float = 3.0
    llm_read_timeout_s: float = 120.0
    history_max_turns: int = 10
    data_dir: Path = PROJECT_ROOT / "data"
    log_level: str = "INFO"


def parse_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE 형식의 .env 파일을 읽는다. 주석(#)과 빈 줄은 무시."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _convert(name: str, raw: str, kind: type) -> object:
    if kind is bool:
        lowered = raw.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"설정 {name.upper()}는 true/false 여야 합니다: {raw!r}")
    if kind is Path:
        p = Path(raw)
        return p if p.is_absolute() else PROJECT_ROOT / p
    try:
        return kind(raw)
    except ValueError as e:
        raise ValueError(f"설정 {name.upper()} 값이 올바르지 않습니다: {raw!r}") from e


def load_config(env: dict[str, str] | None = None, env_file: Path | None = None) -> Config:
    """환경변수와 .env를 합쳐 Config를 만든다."""
    merged = parse_env_file(env_file or PROJECT_ROOT / ".env")
    merged.update(os.environ if env is None else env)
    kinds = {"str": str, "int": int, "float": float, "bool": bool, "Path": Path}
    kwargs: dict[str, object] = {}
    for f in fields(Config):
        raw = merged.get(f.name.upper())
        if raw is not None and raw != "":
            kwargs[f.name] = _convert(f.name, raw, kinds[str(f.type)])
    return Config(**kwargs)
