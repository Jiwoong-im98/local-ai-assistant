"""애플리케이션 설정. 우선순위: 환경변수 > .env > 기본값 (TRD §2)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, fields
from pathlib import Path


FROZEN = bool(getattr(sys, "frozen", False))


def _project_root() -> Path:
    """소스 실행: 저장소 폴더. PyInstaller 패키지 실행: exe가 있는 폴더."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _user_home() -> Path:
    """패키지 실행 때 사용자 데이터 폴더: %LOCALAPPDATA%\\Gora.

    exe 옆(dist\\Gora\\data)에 두면 다시 빌드할 때 PyInstaller가 폴더째 지워 대화·기억·설정이 사라졌다 (2026-12-14 실측).
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Gora"


PROJECT_ROOT = _project_root()
USER_HOME = _user_home() if FROZEN else PROJECT_ROOT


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
    data_dir: Path = USER_HOME / "data"         # 소스: 저장소/data, exe: %LOCALAPPDATA%\Gora\data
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
    # 의미 기반 기억 검색: 'onnx'(기본, 고라 안에서 CPU로 embeddinggemma int8, 처음 쓸 때 309MB 내려받음)
    # / 'ollama:embeddinggemma'(이 PC에서는 대화 모델을 밀어내 멈춘 적 있음) / ''(끔, 키워드만)
    memory_embed_model: str = "onnx"
    # 내 문서 검색: 허용 폴더(문서·다운로드·바탕화면 + EXTRA_FILE_ROOTS)의 txt·md·csv·docx·hwpx(+pdf: pypdf 있을 때)를
    # 백그라운드에서 색인. 읽기만 하고, 내용은 이 PC의 DB에만 둔다.
    doc_search: bool = True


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
    if env_file is not None:
        merged = parse_env_file(env_file)
    else:
        # exe: 사용자 폴더의 .env를 먼저, exe 옆 .env가 있으면 그 값이 우선 (예전 방식도 계속 동작)
        merged = parse_env_file(USER_HOME / ".env") if USER_HOME != PROJECT_ROOT else {}
        merged.update(parse_env_file(PROJECT_ROOT / ".env"))
    merged.update(os.environ if env is None else env)
    kinds = {"str": str, "int": int, "float": float, "bool": bool, "Path": Path}
    kwargs: dict[str, object] = {}
    for f in fields(Config):
        raw = merged.get(f.name.upper())
        if raw is not None and raw != "":
            kwargs[f.name] = _convert(f.name, raw, kinds[str(f.type)])
    return Config(**kwargs)


def adopt_legacy_data(data_dir: Path) -> bool:
    """예전 exe는 데이터를 exe 옆 data\\에 두었다. 새 위치에 DB가 없고 예전 위치에 있으면 한 번 복사해 온다.

    (빌드가 exe 옆 폴더를 지우기 전에 옮겨 둔 사용자, 또는 exe 폴더를 통째로 복사해 쓰던 경우를 위해)
    """
    import shutil
    old = PROJECT_ROOT / "data"
    if not FROZEN or old.resolve() == data_dir.resolve():
        return False
    if (data_dir / "assistant.db").exists() or not (old / "assistant.db").exists():
        return False
    data_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(old, data_dir, dirs_exist_ok=True)
    return True
