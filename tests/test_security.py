"""Phase 8 보안 점검 (spec §6.2). 코드가 바뀌어도 계속 지켜지도록 자동 검사로 둔다.

- 임의 코드·셸 실행 경로 없음 (AST 검사)
- 외부 프로그램 실행은 정해진 두 곳뿐, shell=False, 목록 인자
- 로그에 사용자 말·응답·기억 내용이 남지 않음 (INFO)
- 허용 목록: 절대 경로, 보호 폴더 차단
- 비밀 파일이 git에 들어가지 않음
"""
from __future__ import annotations

import ast
import logging
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["app", "core", "llm", "agent", "voice", "tools", "memory", "database", "gui", "security"]
SOURCES = sorted(p for pkg in PACKAGES for p in (ROOT / pkg).rglob("*.py"))

FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
FORBIDDEN_ATTRS = {("os", "system"), ("os", "popen"), ("os", "startfile"), ("os", "execv"), ("os", "execl"),
                   ("os", "spawnl"), ("os", "spawnv"), ("pickle", "loads"), ("pickle", "load"),
                   ("marshal", "loads"), ("importlib", "import_module")}
FORBIDDEN_MODULES = {"pickle", "marshal", "shelve", "code", "codeop", "runpy"}
# 외부 프로그램을 실행해도 되는 곳 (이유)
SUBPROCESS_ALLOWED = {
    "tools/system.py",       # 허용 목록의 절대 경로 프로그램만 실행 (open_application)
    "voice/tts_engine.py",   # Windows SAPI 대체 TTS (System32 powershell, 문장은 파일로 전달)
    "tools/screen_ocr.py",   # Windows 내장 OCR (코드에 고정된 PowerShell 스크립트, Tool 인자 없음)
}


def test_screen_ocr_tool_takes_no_arguments_and_needs_approval():
    """화면 읽기 Tool은 LLM이 아무 값도 넘길 수 없고(고정 스크립트), 매번 승인·2단계 이상이다."""
    from agent.schemas import NoArgs
    from security.policy import TOOL_LEVEL, PermissionLevel
    from tools import screen_ocr
    spec = screen_ocr.make_specs(lambda: "")[0]
    assert spec.args_model is NoArgs and spec.risk.needs_approval
    assert TOOL_LEVEL[spec.name] >= PermissionLevel.FILES


def _rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def _trees():
    for p in SOURCES:
        yield p, ast.parse(p.read_text(encoding="utf-8"), filename=str(p))


def test_sources_found():
    assert len(SOURCES) > 40


def test_no_dynamic_code_execution():
    bad = []
    for p, tree in _trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id in FORBIDDEN_CALLS:
                    bad.append(f"{_rel(p)}:{node.lineno} {f.id}()")
                if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                        and (f.value.id, f.attr) in FORBIDDEN_ATTRS):
                    bad.append(f"{_rel(p)}:{node.lineno} {f.value.id}.{f.attr}()")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                bad += [f"{_rel(p)}:{node.lineno} import {n}" for n in names if n.split(".")[0] in FORBIDDEN_MODULES]
    assert bad == []


def test_subprocess_only_in_allowed_places_without_shell():
    found = {}
    for p, tree in _trees():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "subprocess"
                    and f.attr in {"run", "Popen", "call", "check_call", "check_output"}):
                continue
            rel = _rel(p)
            found.setdefault(rel, []).append(node.lineno)
            shell = [k for k in node.keywords if k.arg == "shell"]
            assert all(isinstance(k.value, ast.Constant) and k.value.value is False for k in shell), \
                f"{rel}:{node.lineno} shell=True 금지"
            assert node.args and isinstance(node.args[0], (ast.List, ast.Name)) is True, \
                f"{rel}:{node.lineno} 명령은 목록으로 (문자열 명령 금지)"
            assert not (isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str))
    assert set(found) <= SUBPROCESS_ALLOWED, found


def test_tool_handlers_do_not_take_code_or_commands():
    """도구 인자 이름에 코드·명령을 받는 필드가 없다 (LLM이 명령을 넘길 통로가 없음)."""
    from database.db import open_database
    from database.memories import MemoryRepository
    from memory.memory_manager import MemoryManager
    from security.allowlist import Allowlist
    from tools import all_specs
    specs = list(all_specs(Allowlist({}, []))) + MemoryManager(MemoryRepository(open_database(":memory:"))).tool_specs()
    banned = re.compile(r"^(code|cmd|command|script|shell|exec|eval|python|powershell|args?)$", re.I)
    for spec in specs:
        fields = spec.args_model.model_fields
        assert not [f for f in fields if banned.match(f)], spec.name
        assert spec.args_model.model_config.get("extra") == "forbid", spec.name


def test_sapi_rejects_injection_in_voice_name():
    from voice.audio import TTSError
    from voice.tts_engine import SapiTTS
    for bad in ["x'); Remove-Item C:\\a; ('", "a;b", "$(calc)", "a`b"]:
        with pytest.raises(TTSError):
            SapiTTS(bad)
    assert SapiTTS._quote("it's") == "'it''s'"


# ------------------------------------------------------------------ 로그에 민감 정보 없음

SECRET_USER_TEXT = "내 비밀 메모 XYZZY-7731 은 고양이 나비 이야기"
SECRET_REPLY = "응답 안의 비밀 QWERTY-5521"


def test_logs_do_not_contain_user_text_reply_or_memories(tmp_path, caplog):
    from agent.agent import Agent
    from agent.schemas import NoArgs, RiskLevel, ToolResult, ToolSpec
    from agent.tool_registry import ToolRegistry
    from agent.tool_router import ToolRouter
    from core.assistant import Assistant
    from database.db import open_database
    from database.memories import MemoryRepository
    from database.repositories import ConversationRepository
    from database.task_history import TaskHistoryRepository
    from llm.ollama_client import ChatResult, ToolCall
    from memory.memory_manager import MemoryManager
    from security.permission_manager import PermissionManager

    class LLM:
        model = "fake"

        def __init__(self):
            self.script = [ChatResult("", tool_calls=[ToolCall("remember", {"content": "고양이 이름은 나비 XYZZY-7731"})]),
                           ChatResult(SECRET_REPLY), ChatResult(SECRET_REPLY)]

        def chat(self, messages, **kw):
            return self.script.pop(0)

    db = open_database(tmp_path / "s.db")
    mm = MemoryManager(MemoryRepository(db))
    reg = ToolRegistry()
    reg.register(ToolSpec("probe", "p", NoArgs, RiskLevel.LOW, lambda a: ToolResult(True, True, "ok")))
    for s in mm.tool_specs():
        reg.register(s)
    llm = LLM()
    a = Assistant(llm, ConversationRepository(db), max_turns=5, num_ctx=4096,
                  agent=Agent(llm, reg, ToolRouter(reg, PermissionManager(None), TaskHistoryRepository(db))), memory=mm)
    with caplog.at_level(logging.INFO):
        a.send_text(SECRET_USER_TEXT + " 기억해줘")
        a.send_text("고양이 나비 얘기 다시 해줘")       # 기억이 참고 글로 붙는 턴
    assert mm.list(), "기억이 저장돼야 시험이 의미 있음"
    text = "\n".join(r.getMessage() for r in caplog.records)
    for secret in ["XYZZY", "QWERTY", "고양이 이름은", "비밀 메모"]:
        assert secret not in text, secret
    db.close()


def test_logs_do_not_contain_tool_result_text(caplog):
    """도구 결과(문서 발췌·클립보드·화면 글자·검색 결과)는 로그에 남지 않는다 — 12-15 실제 로그에서 자기소개서 문장 발견."""
    from agent.schemas import NoArgs, RiskLevel, ToolResult, ToolSpec
    from agent.tool_registry import ToolRegistry
    from agent.tool_router import ToolRouter
    from security.permission_manager import PermissionManager

    secret = "1. [바탕화면\\자기소개서.hwpx] 저는 1998년 PLUGH-4410 에서 태어났습니다"
    reg = ToolRegistry()
    reg.register(ToolSpec("search_documents", "d", NoArgs, RiskLevel.LOW, lambda a: ToolResult(True, True, secret)))
    router = ToolRouter(reg, PermissionManager(None))
    with caplog.at_level(logging.DEBUG):
        out = router.execute("search_documents", {})
    assert out.message == secret                     # 모델에는 그대로 간다
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "search_documents" in text and "success" in text   # 무엇을 했는지는 남는다
    for leak in ["PLUGH", "자기소개서", "1998"]:
        assert leak not in text, leak


# ------------------------------------------------------------------ 허용 목록

def test_allowlist_paths_are_absolute_and_system_dirs_protected():
    from security.allowlist import Allowlist, protected_dirs
    allow = Allowlist.default()
    for app in allow.apps.values():
        assert Path(app.path).is_absolute(), app.key
    for alias in allow.root_names():
        root = allow.root_by_alias(alias)
        assert root.is_absolute()
        assert not any(root == d or d in root.parents for d in protected_dirs()), root
    windir = Path(r"C:\Windows")
    assert any(d == windir or str(d).lower() == str(windir).lower() for d in protected_dirs())


# ------------------------------------------------------------------ 저장소

def test_secret_files_ignored_and_not_tracked():
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for pat in [".env", "data/", "*.db", ".claude/settings.local.json"]:
        assert pat in gi, pat
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=10,
                                 shell=False).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git 없음")
    assert not [f for f in tracked if f == ".env" or f.endswith((".db", ".sqlite3")) or f.startswith("data/")]


def test_tracked_text_has_no_secret_patterns():
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=10,
                                 shell=False).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git 없음")
    pat = re.compile(r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|hf_[A-Za-z0-9]{30,}"
                     r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
    hits = []
    for f in tracked:
        p = ROOT / f
        if p.suffix.lower() in {".png", ".jpg", ".wav", ".onnx", ".bin"} or not p.is_file():
            continue
        try:
            if pat.search(p.read_text(encoding="utf-8", errors="ignore")):
                hits.append(f)
        except OSError:
            continue
    assert hits == []


def test_requirements_are_pinned():
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            assert re.match(r"^[A-Za-z0-9_.\-\[\]]+==[\w.]+$", line), line
