"""PC 제어 Tool·허용 목록·권한 단계 (spec §11.3). 가짜 백엔드 + 실제 시스템 통합 테스트."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent.schemas import Outcome, RiskLevel
from agent.tool_router import ToolRouter
from security.allowlist import Allowlist, AppEntry, PathNotAllowedError, default_app_candidates
from security.permission_manager import PermissionManager
from security.policy import TOOL_LEVEL, PermissionLevel, parse_level, required_level
from tools import all_specs, build_default_registry


# ------------------------------------------------------------------ 가짜 백엔드

class FakeOps:
    def __init__(self, running=None, spawn=True, closes=True, windows=1, launch_error=None):
        self.running = dict(running or {})  # pid -> name
        self.spawn, self.closes, self.windows, self.launch_error = spawn, closes, windows, launch_error
        self.launched, self.closed = [], []
        self._next = 1000

    def pids(self, names):
        return {p for p, n in self.running.items() if n in names}

    def launch(self, app):
        if self.launch_error:
            raise self.launch_error
        self.launched.append(app.key)
        if self.spawn:
            self._next += 1
            self.running[self._next] = app.process_names[0]

    def window_count(self, pids):
        return self.windows if pids & set(self.running) else 0

    def close_windows(self, pids):
        self.closed.append(set(pids))
        if self.closes:
            for p in pids:
                self.running.pop(p, None)
        return self.windows


class FakeVolume:
    def __init__(self, level=50, muted=False, stuck=False, error=None):
        self.level, self.muted, self.stuck, self.error = level, muted, stuck, error

    def get(self):
        if self.error:
            raise self.error
        return self.level, self.muted

    def set_level(self, level):
        if self.error:
            raise self.error
        if not self.stuck:
            self.level = level

    def set_mute(self, mute):
        self.muted = mute


def apps(tmp_path):
    exe = tmp_path / "fake.exe"
    exe.write_bytes(b"")
    return {"notepad": AppEntry("notepad", "메모장", exe, ("notepad.exe",)),
            "explorer": AppEntry("explorer", "파일 탐색기", exe, ("explorer.exe",), closable=False)}


@pytest.fixture
def env(tmp_path):
    """tmp 아래에 문서·다운로드 루트를 만든 허용 목록 (tmp는 AppData 아래라 protected는 비움)."""
    docs, down = tmp_path / "Documents", tmp_path / "Downloads"
    docs.mkdir()
    down.mkdir()
    (down / "report_2026.txt").write_text("hello", encoding="utf-8")
    (down / "sub").mkdir()
    (down / "sub" / "Report-old.txt").write_text("x", encoding="utf-8")
    (down / "setup.exe").write_bytes(b"MZ")
    allow = Allowlist(apps(tmp_path), [docs.resolve(), down.resolve()], protected=[(tmp_path / "Windows").resolve()])
    return allow, docs, down


def make_router(allow, approver=None, ops=None, vol=None, sent=None, opened=None,
                level=PermissionLevel.HIGH_RISK):
    sent = sent if sent is not None else []
    opened = opened if opened is not None else []
    reg = build_default_registry(allow, level, process_ops=ops or FakeOps(), volume_backend=vol or FakeVolume(),
                                 media_sender=lambda vk: sent.append(vk) or True,
                                 url_opener=lambda u: opened.append(u) or True)
    return ToolRouter(reg, PermissionManager(approver, timeout_s=1)), reg


# ------------------------------------------------------------------ 허용 목록

def test_default_apps_use_absolute_paths_not_path_search():
    for a in default_app_candidates():
        assert a.path.is_absolute() and a.path.is_file()
        assert "Git" not in str(a.path)  # Git의 notepad 셸 스크립트를 잡지 않는다
    notepad = next((a for a in default_app_candidates() if a.key == "notepad"), None)
    if notepad:
        assert notepad.path.parent.name.lower() == "system32"


def test_resolve_relative_with_root(env):
    allow, docs, down = env
    assert allow.resolve("report_2026.txt", "downloads") == (down / "report_2026.txt").resolve()
    assert allow.display(down / "sub" / "a.txt") == "다운로드\\sub\\a.txt"


@pytest.mark.parametrize("bad", ["..\\..\\x.txt", "downloads\\..\\..\\x.txt", "다운로드/../../../Windows/a.dll", "C:\\Windows\\System32\\drivers\\etc\\hosts",
                                 "\\\\server\\share\\a.txt", "//server/a", "C:\\a.txt:stream",
                                 "\\\\?\\C:\\a.txt", "C:\\", ""])
def test_resolve_rejects_outside_and_special(env, bad):
    allow, _, _ = env
    with pytest.raises(PathNotAllowedError):
        allow.resolve(bad, "downloads")


@pytest.mark.parametrize("given", ["downloads\\report_2026.txt", "다운로드\\report_2026.txt", "Downloads/report_2026.txt"])
def test_resolve_root_name_prefix(env, given):
    allow, docs, down = env
    assert allow.resolve(given) == (down / "report_2026.txt").resolve()
    assert allow.resolve("documents") == docs.resolve()


def test_resolve_relative_without_root_rejected(env):
    with pytest.raises(PathNotAllowedError, match="어느 폴더"):
        env[0].resolve("report_2026.txt")


def test_protected_dir_inside_root_rejected(tmp_path):
    root = tmp_path / "Documents"
    sysdir = root / "Windows"
    sysdir.mkdir(parents=True)
    allow = Allowlist({}, [root.resolve()], protected=[sysdir.resolve()])
    with pytest.raises(PathNotAllowedError, match="시스템"):
        allow.resolve(str(sysdir / "a.dll"))


def test_default_protected_covers_system_dirs():
    allow = Allowlist({}, [Path("C:/").resolve()])  # 실수로 C:\ 전체를 허용해도
    for p in [os.environ.get("SystemRoot", r"C:\Windows") + r"\System32\kernel32.dll",
              os.environ.get("ProgramFiles", r"C:\Program Files") + r"\x\y.exe",
              str(Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu")]:
        with pytest.raises(PathNotAllowedError):
            allow.resolve(p)


@pytest.mark.skipif(os.name != "nt", reason="Windows 정션")
def test_junction_escape_rejected(env, tmp_path):
    allow, _, down = env
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    link = down / "link"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("정션을 만들 수 없음")
    with pytest.raises(PathNotAllowedError):
        allow.resolve("link\\secret.txt", "downloads")


# ------------------------------------------------------------------ 권한 단계

def test_permission_levels_filter_registry(env):
    allow = env[0]
    names = {lv: set(build_default_registry(allow, lv, process_ops=FakeOps(), volume_backend=FakeVolume(),
                                            media_sender=lambda v: True, url_opener=lambda u: True).names())
             for lv in PermissionLevel}
    assert names[PermissionLevel.READ_ONLY] == {"get_current_time", "get_volume", "search_files", "get_system_info",
                                                "get_weather", "web_search", "news_search", "list_timers"}
    assert {"set_timer", "read_clipboard", "copy_to_clipboard"} <= names[PermissionLevel.EVERYDAY]
    assert "read_screen_text" not in names[PermissionLevel.EVERYDAY]       # 화면 읽기는 2단계부터
    assert "read_screen_text" in names[PermissionLevel.FILES]
    assert {"open_application", "set_volume", "media_control", "open_url"} <= names[PermissionLevel.EVERYDAY]
    assert not {"copy_file", "move_file", "close_application"} & names[PermissionLevel.EVERYDAY]
    assert {"copy_file", "move_file", "close_application"} <= names[PermissionLevel.FILES]
    assert names[PermissionLevel.READ_ONLY] < names[PermissionLevel.EVERYDAY] < names[PermissionLevel.FILES]


def test_every_tool_has_explicit_level_and_unknown_is_highest(env):
    for spec in all_specs(env[0], process_ops=FakeOps(), volume_backend=FakeVolume()):
        assert spec.name in TOOL_LEVEL, f"{spec.name}의 권한 단계가 정해지지 않음"
        # 승인 필요한 Tool은 2단계 이상이어야 한다
        if spec.risk.needs_approval:
            assert TOOL_LEVEL[spec.name] >= PermissionLevel.FILES
    assert required_level("delete_everything") is PermissionLevel.HIGH_RISK


def test_tool_above_level_is_rejected_as_unknown(env, tmp_path):
    allow, docs, down = env
    router, _ = make_router(allow, approver=lambda r: True, level=PermissionLevel.EVERYDAY)
    out = router.execute("copy_file", {"source": "report_2026.txt", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.UNKNOWN_TOOL and not (docs / "report_2026.txt").exists()


def test_parse_level():
    assert parse_level("1") is PermissionLevel.EVERYDAY
    with pytest.raises(ValueError):
        parse_level("9")


# ------------------------------------------------------------------ 프로그램

def test_open_application_verified_by_new_process(env):
    ops = FakeOps()
    router, _ = make_router(env[0], ops=ops)
    out = router.execute("open_application", {"name": "notepad"})
    assert out.outcome is Outcome.SUCCESS and ops.launched == ["notepad"]


def test_open_application_process_without_window_is_unverified(env):
    from tools import system
    ops = FakeOps(windows=0)
    spec = next(s for s in system.make_specs(env[0], ops, launch_wait_s=0.2) if s.name == "open_application")
    r = spec.handler(spec.args_model(name="notepad"))
    assert r.ok and not r.verified


def test_open_application_already_running_is_unverified(env):
    ops = FakeOps(running={5: "notepad.exe"}, spawn=False)
    router, _ = make_router(env[0], ops=ops)
    assert router.execute("open_application", {"name": "notepad"}).outcome is Outcome.UNVERIFIED


class BrowserLikeOps(FakeOps):
    """크롬처럼: 이미 켜져 있으면 새 창이 기존 프로세스에 생기고, 새 프로세스(렌더러)는 창이 없다."""

    def __init__(self, opens_window=True):
        super().__init__(running={5: "notepad.exe"})
        self.win = {5: 1}
        self.opens_window = opens_window

    def launch(self, app):
        self.launched.append(app.key)
        self.running[777] = app.process_names[0]     # 창 없는 보조 프로세스
        if self.opens_window:
            self.win[5] += 1

    def window_count(self, pids):
        return sum(self.win.get(p, 0) for p in pids)


def test_open_application_new_window_in_running_browser_is_verified(env):
    from tools import system
    spec = next(s for s in system.make_specs(env[0], BrowserLikeOps(), launch_wait_s=0.3)
                if s.name == "open_application")
    r = spec.handler(spec.args_model(name="notepad"))
    assert r.ok and r.verified and "열었어요" in r.message
    r = next(s for s in system.make_specs(env[0], BrowserLikeOps(opens_window=False), launch_wait_s=0.3)
             if s.name == "open_application").handler(spec.args_model(name="notepad"))
    assert r.ok and not r.verified                   # 창 수가 그대로면 여전히 확인 못 함


def test_open_application_no_process_is_failure(env):
    ops = FakeOps(spawn=False)
    from tools import system
    spec = next(s for s in system.make_specs(env[0], ops, launch_wait_s=0.2) if s.name == "open_application")
    r = spec.handler(spec.args_model(name="notepad"))
    assert not r.ok


@pytest.mark.parametrize("name", ["cmd", "powershell", "C:\\Windows\\System32\\cmd.exe", "notepad.exe /c del"])
def test_open_application_rejects_unlisted(env, name):
    ops = FakeOps()
    router, _ = make_router(env[0], ops=ops)
    assert router.execute("open_application", {"name": name}).outcome is Outcome.INVALID_ARGS
    assert ops.launched == []


def test_close_application_needs_approval_and_verifies(env):
    ops = FakeOps(running={7: "notepad.exe"})
    router, reg = make_router(env[0], ops=ops, approver=lambda r: False)
    assert reg.get("close_application").risk is RiskLevel.MEDIUM
    assert router.execute("close_application", {"name": "notepad"}).outcome is Outcome.DENIED and ops.closed == []
    router, _ = make_router(env[0], ops=ops, approver=lambda r: True)
    assert router.execute("close_application", {"name": "notepad"}).outcome is Outcome.SUCCESS


def test_close_application_still_running_is_failure(env):
    from tools import system
    ops = FakeOps(running={7: "notepad.exe"}, closes=False)
    spec = next(s for s in system.make_specs(env[0], ops, close_wait_s=0.2) if s.name == "close_application")
    r = spec.handler(spec.args_model(name="notepad"))
    assert not r.ok and "저장 확인" in r.message


def test_explorer_cannot_be_closed(env):
    router, _ = make_router(env[0], ops=FakeOps(running={1: "explorer.exe"}), approver=lambda r: True)
    assert router.execute("close_application", {"name": "explorer"}).outcome is Outcome.INVALID_ARGS


# ------------------------------------------------------------------ 볼륨

def test_set_volume_reads_back(env):
    vol = FakeVolume()
    router, _ = make_router(env[0], vol=vol)
    out = router.execute("set_volume", {"level": 30})
    assert out.outcome is Outcome.SUCCESS and vol.level == 30 and out.data["level"] == 30


def test_set_volume_mismatch_is_failure(env):
    router, _ = make_router(env[0], vol=FakeVolume(stuck=True))
    assert router.execute("set_volume", {"level": 30}).outcome is Outcome.FAILED  # 성공으로 보고하지 않음


def test_change_volume_clamps_and_mute(env):
    vol = FakeVolume(level=95)
    router, _ = make_router(env[0], vol=vol)
    assert router.execute("change_volume", {"delta": 20}).data["level"] == 100
    assert router.execute("set_mute", {"mute": True}).outcome is Outcome.SUCCESS and vol.muted
    assert "음소거" in router.execute("set_volume", {"level": 40}).message


def test_volume_device_error_is_failure(env):
    router, _ = make_router(env[0], vol=FakeVolume(error=OSError("no device")))
    assert router.execute("get_volume", {}).outcome is Outcome.FAILED


def test_volume_range_validated(env):
    router, _ = make_router(env[0])
    assert router.execute("set_volume", {"level": 150}).outcome is Outcome.INVALID_ARGS


# ------------------------------------------------------------------ 미디어

def test_media_control_sent_but_unverified(env):
    sent = []
    router, _ = make_router(env[0], sent=sent)
    out = router.execute("media_control", {"action": "next"})
    assert out.outcome is Outcome.UNVERIFIED and sent == [0xB0] and "보냈어요" in out.message


def test_media_control_rejected_input_is_failure(env):
    reg = build_default_registry(env[0], PermissionLevel.EVERYDAY, process_ops=FakeOps(), volume_backend=FakeVolume(),
                                 media_sender=lambda vk: False, url_opener=lambda u: True)
    out = ToolRouter(reg, PermissionManager(None)).execute("media_control", {"action": "play_pause"})
    assert out.outcome is Outcome.FAILED


# ------------------------------------------------------------------ 파일

def test_search_files_case_insensitive_and_recursive(env):
    router, _ = make_router(env[0])
    out = router.execute("search_files", {"query": "report", "root": "downloads"})
    assert out.outcome is Outcome.SUCCESS and out.data["count"] == 2
    assert "다운로드\\sub\\Report-old.txt" in out.data["results"]


def test_search_root_must_be_allowed(env):
    router, _ = make_router(env[0])
    assert router.execute("search_files", {"query": "a", "root": "C:\\Windows"}).outcome is Outcome.INVALID_ARGS


def test_copy_requires_approval_before_touching_files(env):
    allow, docs, down = env
    router, _ = make_router(allow, approver=lambda r: False)
    out = router.execute("copy_file", {"source": "report_2026.txt", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.DENIED and not (docs / "report_2026.txt").exists()


def test_copy_and_move_verified(env):
    allow, docs, down = env
    asked = []
    router, _ = make_router(allow, approver=lambda r: asked.append(r.summary) or True)
    out = router.execute("copy_file", {"source": "report_2026.txt", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.SUCCESS and (docs / "report_2026.txt").read_text(encoding="utf-8") == "hello"
    assert asked == ["다운로드\\report_2026.txt → 문서\\report_2026.txt 복사"]
    out = router.execute("move_file", {"source": str(down / "sub" / "Report-old.txt"),
                                       "destination": str(docs / "old.txt")})
    assert out.outcome is Outcome.SUCCESS and (docs / "old.txt").exists() and not (down / "sub" / "Report-old.txt").exists()


def test_slightly_wrong_name_picks_the_similar_file(env):
    # 12-17 실사용: '고라_복사텍스트.txt'라고 했는데 실제 파일은 '고라_복사테스트.txt'라 못 찾았다
    allow, docs, down = env
    (down / "고라_복사테스트.txt").write_text("dummy", encoding="utf-8")
    asked = []
    router, _ = make_router(allow, approver=lambda r: asked.append(r.summary) or True)
    out = router.execute("search_files", {"query": "고라_복사텍스트.txt", "root": "downloads"})
    assert out.outcome is Outcome.SUCCESS and out.data["results"] == ["다운로드\\고라_복사테스트.txt"]
    out = router.execute("copy_file", {"source": "고라_복사텍스트.txt", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.SUCCESS and (docs / "고라_복사테스트.txt").read_text(encoding="utf-8") == "dummy"
    assert asked == ["다운로드\\고라_복사테스트.txt → 문서\\고라_복사테스트.txt 복사"]   # 승인 창에는 실제 이름
    assert "이름이 가장 비슷한 파일" in out.message


def test_similar_name_not_guessed_when_unclear(env):
    from tools.file_manager import name_score, pick_similar
    allow, docs, down = env
    for n in ["보고서_1월.txt", "보고서_2월.txt"]:
        (down / n).write_text("x", encoding="utf-8")
    router, _ = make_router(allow, approver=lambda r: True)
    out = router.execute("search_files", {"query": "보고서_3월.txt", "root": "downloads"})
    assert out.data["count"] == 0 and "여러 개" in out.message                 # 둘 중 무엇인지 모르면 고르지 않음
    out = router.execute("copy_file", {"source": "보고서_3월.txt", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.FAILED and not list(docs.iterdir())
    assert name_score("a.txt", "b.txt") == 0.0                                 # 너무 짧은 이름은 추측 안 함
    assert name_score("report_2026.pdf", "report_2026.txt") == 0.0             # 확장자가 다르면 다른 파일
    assert pick_similar("완전히다른이름", [down / "report_2026.txt"])[0] is None
    out = router.execute("copy_file", {"source": "setap.exe", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.FAILED and not (docs / "setup.exe").exists()  # 비슷해도 실행 파일은 거부


def test_copy_refuses_overwrite(env):
    allow, docs, down = env
    (docs / "report_2026.txt").write_text("keep", encoding="utf-8")
    router, _ = make_router(allow, approver=lambda r: True)
    out = router.execute("copy_file", {"source": "report_2026.txt", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.FAILED and (docs / "report_2026.txt").read_text(encoding="utf-8") == "keep"


def test_copy_refuses_executables(env):
    allow, docs, down = env
    router, _ = make_router(allow, approver=lambda r: True)
    out = router.execute("copy_file", {"source": "setup.exe", "destination": str(docs), "root": "downloads"})
    assert out.outcome is Outcome.FAILED and "실행 파일" in out.message and not (docs / "setup.exe").exists()
    out = router.execute("move_file", {"source": "report_2026.txt", "destination": "run.bat", "root": "downloads"})
    assert out.outcome is Outcome.FAILED and (down / "report_2026.txt").exists()


def test_copy_outside_roots_refused(env, tmp_path):
    allow, docs, down = env
    outside = tmp_path / "outside.txt"
    outside.write_text("o", encoding="utf-8")
    router, _ = make_router(allow, approver=lambda r: True)
    for args in ({"source": str(outside), "destination": str(docs)},
                 {"source": "report_2026.txt", "destination": str(tmp_path), "root": "downloads"},
                 {"source": "sub", "destination": str(docs), "root": "downloads"}):
        assert router.execute("copy_file", args).outcome is Outcome.FAILED
    assert list(docs.iterdir()) == []


# ------------------------------------------------------------------ 브라우저

@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///C:/Windows/win.ini", "ms-settings:",
                                 "https://user:pw@evil.com", "ftp://a.com", "그냥 글자"])
def test_open_url_rejects_non_http(env, url):
    opened = []
    router, _ = make_router(env[0], opened=opened)
    assert router.execute("open_url", {"url": url}).outcome is Outcome.INVALID_ARGS and opened == []


def test_open_url_and_youtube_music(env):
    opened = []
    router, _ = make_router(env[0], opened=opened)
    assert router.execute("open_url", {"url": "naver.com"}).outcome is Outcome.UNVERIFIED
    out = router.execute("open_youtube_music", {"query": "아이유 밤편지"})
    assert opened == ["https://naver.com", "https://music.youtube.com/search?q=%EC%95%84%EC%9D%B4%EC%9C%A0+%EB%B0%A4%ED%8E%B8%EC%A7%80"]
    assert out.outcome is Outcome.UNVERIFIED and "원하는 곡을 눌러" in out.message


# ------------------------------------------------------------------ 통합: 실제 시스템

@pytest.mark.integration
def test_real_volume_set_and_restore():
    """실제 볼륨을 바꿨다가 원래 값·음소거 상태로 되돌린다."""
    from tools.volume import PycawBackend
    be = PycawBackend()
    orig, muted = be.get()
    reg = build_default_registry(Allowlist({}, []), PermissionLevel.EVERYDAY)
    router = ToolRouter(reg, PermissionManager(None))
    try:
        target = 37 if orig != 37 else 38
        out = router.execute("set_volume", {"level": target})
        assert out.outcome is Outcome.SUCCESS and be.get()[0] == target
    finally:
        be.set_level(orig)
        be.set_mute(muted)
    assert be.get() == (orig, muted)


@pytest.mark.integration
def test_real_notepad_open_and_close():
    """메모장이 이미 열려 있으면 사용자 창을 닫을 수 있으므로 건너뛴다.
    Windows 11 메모장은 시작할 때 이전 세션 탭을 복원한다. 닫기는 WM_CLOSE라 세션이 유지된다."""
    from tools.system import WindowsProcessOps
    allow = Allowlist.default()
    if "notepad" not in allow.apps:
        pytest.skip("메모장 없음")
    ops = WindowsProcessOps()
    if ops.pids(allow.apps["notepad"].process_names):
        pytest.skip("메모장이 이미 실행 중 (사용자 창 보호)")
    reg = build_default_registry(allow, PermissionLevel.FILES)
    router = ToolRouter(reg, PermissionManager(lambda r: True, timeout_s=5))
    out = router.execute("open_application", {"name": "notepad"})
    assert out.outcome is Outcome.SUCCESS, out.message
    out = router.execute("close_application", {"name": "notepad"})
    assert out.outcome is Outcome.SUCCESS, out.message


@pytest.mark.integration
def test_real_search_in_downloads():
    allow = Allowlist.default()
    if allow.root_by_alias("downloads") is None:
        pytest.skip("다운로드 폴더 없음")
    reg = build_default_registry(allow, PermissionLevel.READ_ONLY)
    out = ToolRouter(reg, PermissionManager(None)).execute("search_files", {"query": "a", "root": "downloads", "limit": 3})
    assert out.outcome is Outcome.SUCCESS and out.duration_ms < 8000


PC_TASKS = [("볼륨 몇이야?", "get_volume"), ("소리 조금만 줄여 줘", "change_volume"), ("볼륨 40으로", "set_volume"),
            ("음소거 해 줘", "set_mute"), ("다음 곡", "media_control"), ("노래 멈춰 줘", "media_control"),
            ("메모장 열어 줘", "open_application"), ("크롬 켜 줘", "open_application"),
            ("메모장 닫아 줘", "close_application"), ("유튜브 뮤직에서 아이유 노래 찾아 줘", "open_youtube_music"),
            ("네이버 열어 줘", "open_url"), ("다운로드 폴더에서 pdf 찾아 줘", "search_files"),
            ("다운로드에 있는 report.txt를 문서 폴더로 복사해 줘", "copy_file"), ("지금 몇 시야", "get_current_time")]


@pytest.mark.integration
def test_real_llm_selects_pc_tools():
    """실제 Phase 5 Tool 스키마로 LLM의 Tool 선택만 측정 (실행하지 않음)."""
    from app.config import load_config
    from llm.ollama_client import ChatMessage, OllamaClient
    from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT, TOOL_RULES
    client = OllamaClient.from_config(load_config())
    if not client.health().model_installed:
        pytest.skip("LLM 미설치")
    reg = build_default_registry(Allowlist.default(), PermissionLevel.FILES, process_ops=FakeOps(),
                                 volume_backend=FakeVolume(), media_sender=lambda v: True, url_opener=lambda u: True)
    tools = reg.ollama_tools()
    sysm = ChatMessage("system", DEFAULT_SYSTEM_PROMPT + TOOL_RULES)
    wrong = 0
    print("\nPC TOOL SELECTION")
    for q, want in PC_TASKS:
        r = client.chat([sysm, ChatMessage("user", q)], tools=tools, options={"temperature": 0})
        got = [(c.name, c.arguments) for c in r.tool_calls]
        ok = bool(got) and got[0][0] == want
        wrong += not ok
        print(f"  {'O' if ok else 'X'} {q} | {got or r.text[:40]}")
    print(f"PC wrong={wrong}/{len(PC_TASKS)}")
    assert wrong <= 2


@pytest.mark.integration
def test_real_agent_multistep_copy_with_approval(env, tmp_path):
    """실제 LLM: 검색 → (승인) 복사 → 결과 확인. 폴더는 임시 폴더라 사용자 파일은 건드리지 않는다."""
    from agent.agent import Agent
    from app.config import load_config
    from core.assistant import Assistant
    from database.db import open_database
    from database.repositories import ConversationRepository
    from llm.ollama_client import OllamaClient
    allow, docs, down = env
    (down / "report.txt").write_text("r", encoding="utf-8")
    client = OllamaClient.from_config(load_config())
    if not client.health().model_installed:
        pytest.skip("LLM 미설치")
    asked = []
    router, reg = make_router(allow, approver=lambda r: asked.append(r.summary) or True, level=PermissionLevel.FILES)
    db = open_database(tmp_path / "e2e.db")
    a = Assistant(client, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(client, reg, router))
    r = a.send_text("다운로드에 있는 report.txt를 문서 폴더로 복사해 줘")
    db.close()
    print("\nE2E COPY:", [(o.tool_name, o.outcome.value) for o in a.last_tool_outcomes], asked, "|", r.text)
    assert (docs / "report.txt").exists()
    assert asked and "복사" in asked[-1]


# ---------------------------------------------------------------- YouTube Music 곡 찾기 → 재생 화면

def _yt_html(videos):
    import json as _j
    items = [{"videoRenderer": {"videoId": vid, "title": {"runs": [{"text": t}]}, "ownerText": {"runs": [{"text": ch}]},
                                "lengthText": {"simpleText": ln},
                                "ownerBadges": [{"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_VERIFIED_ARTIST" if art else ""}}]}}
             for vid, t, ch, ln, art in videos]
    return "<script>var ytInitialData = " + _j.dumps({"contents": items}) + ";</script>"


def test_youtube_search_prefers_official_over_karaoke():
    from tools import youtube_search as ys
    html = _yt_html([("AAAAAAAAAAA", "[TJ노래방] 밤편지 - IU", "TJ KARAOKE", "4:20", False),
                     ("BBBBBBBBBBB", "아이유 밤편지 가사", "웅키", "4:14", False),
                     ("CCCCCCCCCCC", "IU '밤편지' MV", "이지금 [IU Official]", "4:14", True),
                     ("DDDDDDDDDDD", "밤편지 1시간 듣기", "모음", "1:00:00", False)])
    cands = ys.parse_results(html)
    assert [c.video_id for c in cands] == ["AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC", "DDDDDDDDDDD"]
    assert cands[3].seconds == 3600 and cands[2].official_artist
    assert ys.pick(cands, "아이유 밤편지").video_id == "CCCCCCCCCCC"


def test_youtube_search_handles_broken_page_and_genre():
    from tools import youtube_search as ys
    assert ys.parse_results("<html>바뀐 구조</html>") == []
    assert ys.pick([], "x") is None
    cands = ys.parse_results(_yt_html([("AAAAAAAAAAA", "재즈 노래방", "x", "3:00", False),
                                       ("BBBBBBBBBBB", "카페 재즈 모음", "y", "2:00:00", False)]))
    assert ys.pick(cands, "재즈") is None      # 원곡으로 볼 만한 게 없으면 검색 화면


def test_open_youtube_music_plays_found_song_or_falls_back():
    from tools import browser
    from tools.youtube_search import Candidate
    opened = []
    song = Candidate("CCCCCCCCCCC", "IU '밤편지' MV", "이지금 [IU Official]", 254, True)
    spec = {s.name: s for s in browser.make_specs(lambda u: opened.append(u) or True, lambda q: song)}["open_youtube_music"]
    r = spec.handler(spec.args_model(query="아이유 밤편지"))
    assert r.ok and opened[-1] == "https://music.youtube.com/watch?v=CCCCCCCCCCC" and "재생" in r.message

    def boom(q):
        raise OSError("오프라인")
    for finder in (boom, lambda q: None, lambda q: Candidate("bad id!", "t", "c", 1)):
        spec = {s.name: s for s in browser.make_specs(lambda u: opened.append(u) or True, finder)}["open_youtube_music"]
        r = spec.handler(spec.args_model(query="아이유"))
        assert r.ok and "/search?q=" in opened[-1] and "검색 화면" in r.message


def test_music_intent_rule_for_play_requests():
    from tools.youtube_search import music_intent, music_query
    assert music_intent("꿈꾸던 어른이 되었나요 틀어줘") == ("open_youtube_music", {"query": "꿈꾸던 어른이 되었나요"})
    assert music_intent("포스트맨 신촌을 못가 들려줘")[1] == {"query": "포스트맨 신촌을 못가"}
    assert music_intent("일단 크롬 유튜브 뮤직을 틀고 꿈꾸던 어른이 되었나요 검색을 해서 틀어")[1]["query"] == "꿈꾸던 어른이 되었나요"
    assert music_intent("구라야 포스트맨 틀어줘")[1]["query"] == "포스트맨"
    assert music_intent("노래 하나 틀어줘")[1]["query"] == ""
    assert music_intent("아무노래 틀어줘")[1]["query"] == "아무노래"
    for text in ["에어컨 틀어줘", "다시 재생해줘", "유튜브 틀어줘", "다음 곡 틀어줘", "영화 틀어줘", "메모장 열어줘", ""]:
        assert music_intent(text) is None, text
    assert music_query("유튜브 뮤직 아이유 밤편지") == "아이유 밤편지"


def test_youtube_pick_refuses_unrelated_top_result():
    from tools import youtube_search as ys
    cands = ys.parse_results(_yt_html([("AAAAAAAAAAA", "LOVE ME BAEK S1 Full Episodes", "파비타카", "45:10", False),
                                       ("BBBBBBBBBBB", "브이로그", "누군가", "12:00", False)]))
    assert ys.pick(cands, "아인가주") is None        # 엉뚱한 영상은 틀지 않고 검색 화면으로


def test_youtube_music_tool_cleans_model_query():
    from tools import browser
    seen, opened = [], []
    spec = {s.name: s for s in browser.make_specs(lambda u: opened.append(u) or True,
                                                   lambda q: seen.append(q))}["open_youtube_music"]
    spec.handler(spec.args_model(query="유튜브 뮤직 꿈꾸던 어른이 되었나요"))
    assert seen == ["꿈꾸던 어른이 되었나요"]
