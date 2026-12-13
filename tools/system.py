"""허용된 프로그램 실행·종료 (FR-30, FR-31, TRD §7).

- 실행: allowlist의 절대 경로를 shell=False로 실행 → 프로세스가 생겼는지 psutil로 확인.
- 종료: 강제 종료(TerminateProcess) 대신 창에 WM_CLOSE를 보내 앱이 저장 확인을 띄울 수 있게 한다.
  닫힌 것을 확인해야 성공. medium(승인 필요).
"""
from __future__ import annotations

import ctypes
import logging
import subprocess
import time
from typing import Literal, Protocol

from pydantic import Field, create_model

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec
from security.allowlist import Allowlist, AppEntry

log = logging.getLogger(__name__)


class ProcessOps(Protocol):
    def pids(self, names: tuple[str, ...]) -> set[int]: ...
    def launch(self, app: AppEntry) -> None: ...
    def window_count(self, pids: set[int]) -> int: ...   # 보이는 최상위 창 수
    def close_windows(self, pids: set[int]) -> int: ...


class WindowsProcessOps:
    def pids(self, names: tuple[str, ...]) -> set[int]:
        import psutil
        wanted = {n.lower() for n in names}
        out = set()
        for p in psutil.process_iter(["name"]):
            try:
                if (p.info["name"] or "").lower() in wanted:
                    out.add(p.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return out

    def launch(self, app: AppEntry) -> None:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(app.path), *app.args], shell=False, close_fds=True, creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @staticmethod
    def _windows(pids: set[int]) -> list[int]:
        """해당 프로세스들의 보이는 최상위(소유자 없는) 창 핸들."""
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        found: list[int] = []
        proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, _):
            h = ctypes.c_void_p(hwnd)
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value in pids and user32.IsWindowVisible(h) and not user32.GetWindow(h, 4):  # GW_OWNER
                found.append(hwnd)
            return True

        user32.EnumWindows(proto(cb), 0)
        return found

    def window_count(self, pids: set[int]) -> int:
        return len(self._windows(pids)) if pids else 0

    def close_windows(self, pids: set[int]) -> int:
        """WM_CLOSE를 보낸다 (강제 종료 아님 → 앱이 저장 확인·세션 저장을 할 수 있음). 보낸 창 수."""
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnds = self._windows(pids)
        for h in hwnds:
            user32.PostMessageW(ctypes.c_void_p(h), 0x0010, 0, 0)  # WM_CLOSE
        return len(hwnds)


def _wait(cond, timeout_s: float, step: float = 0.2) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def make_specs(allow: Allowlist, ops: ProcessOps | None = None, *, launch_wait_s: float = 6.0,
               close_wait_s: float = 5.0) -> list[ToolSpec]:
    if not allow.apps:
        return []
    ops = ops or WindowsProcessOps()
    keys = tuple(allow.apps)
    names_ko = ", ".join(f"{a.key}={a.display}" for a in allow.apps.values())
    OpenArgs = create_model("OpenAppArgs", __base__=ToolArgs,
                            name=(Literal[keys], Field(description=f"프로그램 이름: {names_ko}")))  # type: ignore[valid-type]
    closable = tuple(k for k, a in allow.apps.items() if a.closable)

    def open_application(args) -> ToolResult:
        app = allow.apps[args.name]
        before = ops.pids(app.process_names)
        windows_before = ops.window_count(before)
        try:
            ops.launch(app)
        except OSError as e:
            return ToolResult(False, True, f"{app.display}을(를) 실행하지 못했어요 ({type(e).__name__}).")

        # 확인: 새 프로세스의 창이 보이거나, 같은 프로그램의 창 수가 늘었으면 열린 것.
        # 크롬·엣지처럼 이미 켜져 있으면 새 프로세스는 기존 프로세스에 '새 창'을 맡기고 끝나서
        # 새 창이 기존 프로세스에 생긴다 (실측: 창은 떴는데 '확인하지 못했어요'로 보고되던 원인).
        def opened() -> bool:
            now = ops.pids(app.process_names)
            return ops.window_count(now - before) > 0 or ops.window_count(now) > windows_before

        if _wait(opened, launch_wait_s):
            return ToolResult(True, True, f"{app.display}을(를) 열었어요.", {"app": app.key})
        if ops.pids(app.process_names) - before:
            return ToolResult(True, False, f"{app.display}을(를) 실행했지만 창이 뜬 것은 확인하지 못했어요.",
                              {"app": app.key})
        if before and ops.pids(app.process_names):
            return ToolResult(True, False, f"{app.display}은(는) 이미 실행 중이라 새 창이 열렸는지 확인하지 못했어요.",
                              {"app": app.key})
        return ToolResult(False, True, f"{app.display}을(를) 실행했지만 프로세스가 보이지 않아요.")

    specs = [ToolSpec("open_application", f"허용된 프로그램을 실행한다. 가능한 이름: {names_ko}",
                      OpenArgs, RiskLevel.LOW, open_application, timeout_s=launch_wait_s + 4,
                      summary=lambda a: f"{allow.apps[a.name].display} 실행")]

    if closable:
        CloseArgs = create_model("CloseAppArgs", __base__=ToolArgs,
                                 name=(Literal[closable], Field(description="닫을 프로그램 이름")))  # type: ignore[valid-type]

        def close_application(args) -> ToolResult:
            app = allow.apps[args.name]
            pids = ops.pids(app.process_names)
            if not pids:
                return ToolResult(False, True, f"{app.display}은(는) 실행 중이 아니에요.")
            _wait(lambda: ops.window_count(pids) > 0, 2.0)  # 막 실행된 앱은 창이 늦게 뜬다
            sent = ops.close_windows(pids)
            if sent == 0:
                return ToolResult(False, True, f"{app.display}의 열린 창을 찾지 못해 닫지 못했어요.")
            if _wait(lambda: not (ops.pids(app.process_names) & pids), close_wait_s):
                return ToolResult(True, True, f"{app.display}을(를) 닫았어요.", {"app": app.key})
            return ToolResult(False, True, f"{app.display}에 닫기 요청을 보냈지만 아직 실행 중이에요. "
                                           "저장 확인 창이 떠 있을 수 있어요.")

        specs.append(ToolSpec("close_application", "실행 중인 허용 프로그램의 창을 닫는다 (승인 필요).",
                              CloseArgs, RiskLevel.MEDIUM, close_application, timeout_s=close_wait_s + 4,
                              summary=lambda a: f"{allow.apps[a.name].display}의 모든 창 닫기"))
    return specs
