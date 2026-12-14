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
