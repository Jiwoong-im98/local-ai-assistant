"""애플리케이션 설정. 우선순위: 환경변수 > .env > 기본값 (TRD §2)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, fields
from pathlib import Path


def _project_root() -> Path:
    """소스 실행: 저장소 폴더. PyInstaller 패키지 실행: exe가 있는 폴더 (.env·data/를 exe 옆에 둔다)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


PROJECT_ROOT = _project_root()


@dataclass(frozen=True)
class Config:
    ollama_host: str = "http://localhost:11434"
    llm_model: str = "qwen3:4b-instruct-2507-q4_K_M"  # TRD ADR-09
    llm_num_ctx: int = 8192
    llm_think: bool = False
    llm_temperature: float = 0.7
    llm_keep_alive: str = "30m"
    llm_connect_timeout_s: float = 3.0
    llm_read_timeout_s: float = 120.0
    history_max_turns: int = 10
    data_dir: Path = PROJECT_ROOT / "data"
    log_level: str = "INFO"
    # 음성 (Phase 3, 03_voice/output/engine-selection.md)
    voice_enabled: bool = True
    voice_preload: bool = True           # 시작 시 STT·TTS 모델을 백그라운드로 미리 불러오기
    stt_model: str = "large-v3-turbo"
    stt_device: str = "auto"             # auto | cuda | cpu
    stt_gpu_compute: str = "int8_float16"
    stt_cpu_model: str = "small"         # GPU를 못 쓸 때
    tts_engine: str = "supertonic"       # supertonic | sapi
    tts_model: str = "supertonic-3"
    tts_voice: str = "F1"                # F1~F5, M1~M5
    tts_for_text: bool = False           # 텍스트 입력의 응답도 소리로 읽기
    mic_device: str = ""                 # 비우면 Windows 기본 입력 장치
    max_record_s: float = 30.0
    # Agent / Tool (Phase 4)
    tools_enabled: bool = True
    approval_timeout_s: float = 60.0     # 승인 요청에 답이 없으면 자동 거부
    agent_max_rounds: int = 4
    # PC 제어 (Phase 5) — 권한 단계: security/policy.py
    permission_level: int = 2            # 0 조회만 / 1 일상 제어 / 2 파일·종료(승인) / 3 고위험(승인)
    extra_file_roots: str = ""           # 문서·다운로드·바탕화면 외에 허용할 폴더 (; 로 구분)
    weather_city: str = "서울"            # 날씨를 물을 때 도시를 말하지 않으면 이 도시
    # 의미 기반 기억 검색 (Ollama 임베딩 모델). 기본 꺼짐: 이 PC의 Ollama는 모델을 하나만 올려 두어, 임베딩 모델이
    # 올라오면 대화 모델이 밀려나 다음 답이 5초 늦거나(GPU) 아예 멈췄다(CPU, 2026-12-14 실측). 켜려면 embeddinggemma
    memory_embed_model: str = ""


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
