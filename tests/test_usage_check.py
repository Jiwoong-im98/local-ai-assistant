"""실사용 점검 보고서 (tests/usage_check.py)와 그 재료가 되는 로그 기록."""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import usage_check as uc  # noqa: E402

LOG = """\
2026-12-16 09:00:00,001 INFO app 고라 시작: pid 10, exe
2026-12-16 09:01:00,001 INFO core.assistant 턴 끝: text ok 1.20s 도구 1개
2026-12-16 09:02:00,001 INFO gui.main_window 음성 턴: 인식 0.31s, 첫 소리 1.40s
2026-12-16 09:02:01,001 INFO core.assistant 턴 끝: voice ok 2.50s 도구 0개
2026-12-16 09:03:00,001 WARNING memory.doc_index 문서 임베딩 실패, 키워드만: OSError
Traceback (most recent call last):
  File "x.py", line 1
2026-12-16 10:00:00,001 INFO app 고라 시작: pid 11, exe
2026-12-16 10:05:00,001 INFO core.assistant 턴 끝: text cancelled 25.00s 도구 0개
2026-12-16 10:06:00,001 INFO gui.main_window 고라 종료: 정상 (실행 6분)
2026-12-17 08:00:00,001 INFO app 고라 시작: pid 12, exe
"""


def test_parse_log_sessions_turns_and_problems():
    r = uc.parse_log(LOG.splitlines())
    assert r.starts == ["2026-12-16 09:00:00", "2026-12-16 10:00:00", "2026-12-17 08:00:00"]
    assert r.exits == ["2026-12-16 10:06:00"]
    # 첫 실행은 종료 기록 없이 다음 시작이 옴 → 비정상. 마지막 실행은 고라가 안 떠 있으면 비정상
    assert r.abnormal == ["2026-12-16 09:00:00", "2026-12-17 08:00:00"]
    assert [t[2] for t in r.turns] == ["ok", "ok", "cancelled"] and r.turns[2][3] == 25.0
    assert r.voice == [(0.31, 1.40)]
    assert list(r.problems) == ["WARNING memory.doc_index"]


def test_parse_log_running_now_and_since():
    r = uc.parse_log(LOG.splitlines(), alive=True)
    assert r.running_now == "2026-12-17 08:00:00" and r.abnormal == ["2026-12-16 09:00:00"]
    assert uc.parse_log(LOG.splitlines(), since="2026-12-17").turns == []


def test_read_log_lines_rotated_order(tmp_path):
    (tmp_path / "assistant.log.2").write_text("a\n", encoding="utf-8")
    (tmp_path / "assistant.log.1").write_text("b\n", encoding="utf-8")
    (tmp_path / "assistant.log").write_text("c\n", encoding="utf-8")
    assert uc.read_log_lines(tmp_path) == ["a", "b", "c"]


def _data_dir(tmp_path: Path) -> Path:
    from database.db import open_database
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "assistant.log").write_text(LOG, encoding="utf-8")
    open_database(data / "assistant.db").close()      # 스키마만 만들기
    import sqlite3
    db = sqlite3.connect(data / "assistant.db")
    rows = [("2026-12-16T09:01:00", "search_documents", "success", None, '{"query": "SECRET-ARG 자기소개서"}'),
            ("2026-12-16T09:05:00", "copy_file", "denied", 0, "{}"),
            ("2026-12-16T09:06:00", "open_application", "failed", None, "{}")]
    for ts, name, outcome, approved, args in rows:
        db.execute("INSERT INTO task_history (tool_name, args_json, outcome, approved, ok, verified, message, started_at) "
                   "VALUES (?, ?, ?, ?, 1, 1, ?, ?)", (name, args, outcome, approved, "결과 SECRET-MSG", ts))
    db.commit()
    db.close()
    return data


def test_report_has_numbers_but_no_content(tmp_path):
    data = _data_dir(tmp_path)
    text = uc.build_report(data, alive=False)
    assert "실행 3번, 정상 종료 1번" in text
    assert "종료 기록 없이 끝난 실행 2번" in text
    assert "20초 넘은 턴 1개" in text
    assert "search_documents: success 1" in text
    assert "승인 요청 1번: 승인 0, 거부·시간 초과 1" in text
    assert "open_application → failed" in text
    assert "DB 무결성: ok" in text and "첫 점검" in text
    for leak in ["SECRET-ARG", "SECRET-MSG", "자기소개서"]:
        assert leak not in text, leak
    assert json.loads((data / "usage_check_last.json").read_text(encoding="utf-8"))["counts"]["task_history"] == 3


def test_report_flags_count_drop(tmp_path):
    data = _data_dir(tmp_path)
    (data / "usage_check_last.json").write_text(json.dumps({"counts": {"conversations": 5, "task_history": 3}}),
                                                encoding="utf-8")
    text = uc.build_report(data, save=False)
    assert "conversations: 5 → 0" in text and "task_history" not in text.split("## 5.")[1].split("⚠")[-1]


def test_report_opens_db_read_only(tmp_path):
    data = _data_dir(tmp_path)
    before = (data / "assistant.db").stat().st_mtime_ns
    uc.build_report(data, save=False)
    assert (data / "assistant.db").stat().st_mtime_ns == before


def test_assistant_logs_turn_time_without_text(tmp_path, caplog):
    from core.assistant import Assistant
    from database.db import open_database
    from database.repositories import ConversationRepository
    from llm.ollama_client import ChatResult

    class LLM:
        model = "fake"

        def chat(self, messages, **kw):
            return ChatResult("답 안의 비밀 FROTZ-1")

    db = open_database(tmp_path / "a.db")
    a = Assistant(LLM(), ConversationRepository(db), max_turns=5, num_ctx=4096)
    with caplog.at_level(logging.INFO):
        a.send_text("내 말 비밀 XYZZY-2")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert uc.TURN.search(text), text
    assert "XYZZY" not in text and "FROTZ" not in text
    db.close()


def test_slow5_never_exceeds_max():
    """12-16 실측: 5턴에서 '느린 5%' 21.4초 > 최대 17.5초 (exclusive 분위수) → 표본 범위 안으로."""
    import re
    import statistics
    secs = [4.0, 8.0, 10.2, 12.0, 17.5]
    assert statistics.quantiles(secs, n=20, method="inclusive")[-1] <= max(secs)
    src = open(uc.__file__, encoding="utf-8").read()
    assert re.search(r'quantiles\(secs, n=20, method="inclusive"\)', src)
