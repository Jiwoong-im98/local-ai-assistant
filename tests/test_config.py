from pathlib import Path

import pytest

from app.config import PROJECT_ROOT, load_config, parse_env_file


def test_defaults(tmp_path):
    cfg = load_config(env={}, env_file=tmp_path / "none.env")
    assert cfg.llm_model == "qwen3:4b-instruct-2507-q4_K_M"
    assert cfg.llm_num_ctx == 8192   # 도구 23개 스키마가 4096을 넘음 (2026-12-14 실측 5212토큰)
    assert cfg.llm_think is False


def test_env_file_then_environment_override(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# c\nLLM_MODEL=qwen3:1.7b\nLLM_NUM_CTX=2048\nLLM_THINK=true\nDATA_DIR=./x\n", encoding="utf-8")
    assert parse_env_file(f)["LLM_MODEL"] == "qwen3:1.7b"
    cfg = load_config(env={"LLM_NUM_CTX": "8192"}, env_file=f)
    assert cfg.llm_model == "qwen3:1.7b"
    assert cfg.llm_num_ctx == 8192
    assert cfg.llm_think is True
    assert cfg.data_dir == PROJECT_ROOT / "x"


def test_bad_value_raises(tmp_path):
    with pytest.raises(ValueError, match="LLM_NUM_CTX"):
        load_config(env={"LLM_NUM_CTX": "abc"}, env_file=tmp_path / "none.env")
    with pytest.raises(ValueError, match="LLM_THINK"):
        load_config(env={"LLM_THINK": "maybe"}, env_file=tmp_path / "none.env")


# ------------------------------------------------------------------ exe 데이터 위치 (빌드가 exe 옆 폴더를 지움)

def test_user_home_is_localappdata(monkeypatch, tmp_path):
    import app.config as c
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert c._user_home() == tmp_path / "Gora"


def test_source_run_keeps_repo_data_dir():
    import app.config as c
    if not c.FROZEN:
        assert c.USER_HOME == c.PROJECT_ROOT and c.Config().data_dir == c.PROJECT_ROOT / "data"


def test_adopt_legacy_data_copies_once(monkeypatch, tmp_path):
    import app.config as c
    exe_dir, new = tmp_path / "dist", tmp_path / "local" / "Gora" / "data"
    (exe_dir / "data" / "logs").mkdir(parents=True)
    (exe_dir / "data" / "assistant.db").write_bytes(b"old")
    monkeypatch.setattr(c, "PROJECT_ROOT", exe_dir)
    monkeypatch.setattr(c, "FROZEN", False)
    assert c.adopt_legacy_data(new) is False                # 소스 실행이면 아무것도 안 함
    monkeypatch.setattr(c, "FROZEN", True)
    assert c.adopt_legacy_data(new) is True and (new / "assistant.db").read_bytes() == b"old"
    (exe_dir / "data" / "assistant.db").write_bytes(b"older")
    assert c.adopt_legacy_data(new) is False and (new / "assistant.db").read_bytes() == b"old"   # 새 DB는 덮지 않음


def test_frozen_env_files_user_then_exe(monkeypatch, tmp_path):
    import app.config as c
    exe_dir, home = tmp_path / "dist", tmp_path / "home"
    exe_dir.mkdir(); home.mkdir()
    (home / ".env").write_text("WEATHER_CITY=부산\nLLM_NUM_CTX=4096\n", encoding="utf-8")
    (exe_dir / ".env").write_text("LLM_NUM_CTX=2048\n", encoding="utf-8")
    monkeypatch.setattr(c, "PROJECT_ROOT", exe_dir)
    monkeypatch.setattr(c, "USER_HOME", home)
    cfg = c.load_config(env={})
    assert cfg.weather_city == "부산" and cfg.llm_num_ctx == 2048   # exe 옆 .env가 우선
