"""Phase 8 출시 점검에서 바꾼 부분: 패키지 실행 경로, 도구 호출 기록의 저장·표시."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import app.config as config
from database.repositories import StoredMessage
from memory.conversation import describe_tool_record, parse_tool_record, to_chat_messages, tool_record


def test_project_root_is_exe_folder_when_frozen(monkeypatch, tmp_path):
    exe = tmp_path / "Gora" / "Gora.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    try:
        assert config._project_root() == exe.parent.resolve()
    finally:
        monkeypatch.delattr(sys, "frozen")
    assert config._project_root() == Path(config.__file__).resolve().parent.parent


def _row(content, role="tool"):
    return StoredMessage(id=1, conversation_id=1, role=role, content=content, status="complete", input_mode="text",
                         created_at="2026-12-10 18:00:00")


def test_tool_record_round_trip():
    rec = tool_record("set_volume", {"level": 30}, json.dumps({"status": "success", "message": "볼륨 30"},
                                                                 ensure_ascii=False))
    assert parse_tool_record(rec)["args"] == {"level": 30}
    assert describe_tool_record(rec) == ("set_volume", "success", "볼륨 30")
    msgs = to_chat_messages(_row(rec))
    assert [m.role for m in msgs] == ["assistant", "tool"]
    assert msgs[0].tool_calls[0].name == "set_volume" and msgs[1].tool_name == "set_volume"


def test_broken_tool_record_is_safe():
    for bad in ("", "not json", "[1,2]", json.dumps({"name": "x", "result": "not json"})):
        name, status, message = describe_tool_record(bad)
        assert isinstance(name, str) and isinstance(status, str) and isinstance(message, str)
        to_chat_messages(_row(bad))      # 예외 없이 처리


def test_console_shows_tool_row_as_result_line():
    from app.main import format_message
    rec = tool_record("open_application", {"name": "메모장"},
                      json.dumps({"status": "success", "message": "메모장을 열었어요"}, ensure_ascii=False))
    line = format_message(_row(rec))
    assert "✓ [open_application] 메모장을 열었어요" in line and "비서>" not in line
