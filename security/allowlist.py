"""실행 허용 프로그램과 허용 파일 루트 (spec §6.2, TRD §7).

- 프로그램은 **절대 경로**로만 실행한다. PATH 검색을 쓰지 않는다
  (개발 PC에서 `where notepad`가 Git의 notepad 셸 스크립트를 먼저 찾는 것을 확인함).
- 파일 경로는 resolve() 후 허용 루트 하위인지 확인한다 (.., 심볼릭 링크·정션 우회 방지).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path


class PathNotAllowedError(ValueError):
    """허용 루트 밖 경로. message는 사용자에게 보여줄 한국어."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class AppEntry:
    key: str                         # Tool 인자로 쓰는 이름 (예: "notepad")
    display: str                     # 한국어 이름
    path: Path                       # 실행 파일 절대 경로
    process_names: tuple[str, ...]   # 실행 확인·종료에 쓰는 프로세스 이름 (소문자)
    closable: bool = True            # 탐색기처럼 닫으면 안 되는 것은 False
    args: tuple[str, ...] = ()


def _env_path(var: str, *parts: str) -> Path | None:
    base = os.environ.get(var)
    return Path(base, *parts) if base else None


def default_app_candidates() -> list[AppEntry]:
    """PRD 미결 3의 예시 목록 (메모장, 계산기, 탐색기, 크롬, VS Code). 설치된 것만 쓴다."""
    win = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    cands: list[tuple[str, str, list[Path | None], tuple[str, ...], bool]] = [
        ("notepad", "메모장", [win / "System32" / "notepad.exe"], ("notepad.exe",), True),
        # Windows 11 계산기는 calc.exe가 CalculatorApp.exe를 띄우고 바로 끝난다
        ("calculator", "계산기", [win / "System32" / "calc.exe"], ("calculatorapp.exe", "calc.exe"), True),
        ("explorer", "파일 탐색기", [win / "explorer.exe"], ("explorer.exe",), False),
        ("chrome", "크롬", [_env_path("ProgramFiles", "Google", "Chrome", "Application", "chrome.exe"),
                          _env_path("ProgramFiles(x86)", "Google", "Chrome", "Application", "chrome.exe"),
                          _env_path("LOCALAPPDATA", "Google", "Chrome", "Application", "chrome.exe")],
         ("chrome.exe",), True),
        ("vscode", "VS Code", [_env_path("LOCALAPPDATA", "Programs", "Microsoft VS Code", "Code.exe"),
                               _env_path("ProgramFiles", "Microsoft VS Code", "Code.exe")],
         ("code.exe",), True),
    ]
    out = []
    for key, display, paths, procs, closable in cands:
        path = next((p for p in paths if p is not None and p.is_file()), None)
        if path is not None:
            out.append(AppEntry(key, display, path, procs, closable))
    return out


def default_file_roots() -> list[Path]:
    """PRD 미결 4의 예시 (문서, 다운로드, 바탕화면). OneDrive로 옮겨진 폴더도 찾는다."""
    home = Path.home()
    roots = []
    for name in ("Documents", "Downloads", "Desktop"):
        for cand in (home / name, home / "OneDrive" / name):
            if cand.is_dir():
                roots.append(cand)
                break
    return roots


def protected_dirs() -> list[Path]:
    """허용 루트 안에 있더라도 절대 접근하지 않는 폴더 (시스템·프로그램·앱 데이터)."""
    env = os.environ
    cands = [env.get("SystemRoot", r"C:\Windows"), env.get("ProgramFiles"), env.get("ProgramFiles(x86)"),
             env.get("ProgramData"), env.get("APPDATA"), env.get("LOCALAPPDATA"),
             str(Path.home() / "AppData"), r"C:\$Recycle.Bin", r"C:\System Volume Information", r"C:\Recovery"]
    out = []
    for c in cands:
        if c:
            try:
                out.append(Path(c).resolve())
            except OSError:
                continue
    return out


ROOT_ALIASES = {"documents": "Documents", "downloads": "Downloads", "desktop": "Desktop"}
ROOT_KO = {"documents": "문서", "downloads": "다운로드", "desktop": "바탕화면"}

_ADS = re.compile(r"^[A-Za-z]:.*:")  # 드라이브 뒤에 ':'가 또 있으면 대체 데이터 스트림


@dataclass
class Allowlist:
    apps: dict[str, AppEntry] = field(default_factory=dict)
    roots: list[Path] = field(default_factory=list)
    protected: list[Path] = field(default_factory=protected_dirs)

    @classmethod
    def default(cls, extra_roots: list[Path] | None = None) -> "Allowlist":
        apps = {a.key: a for a in default_app_candidates()}
        roots = default_file_roots() + [Path(p) for p in (extra_roots or [])]
        return cls(apps, [r.resolve() for r in roots if Path(r).is_dir()])

    # ------------------------------------------------------------------ 프로그램

    def app(self, key: str) -> AppEntry | None:
        return self.apps.get(key)

    # ------------------------------------------------------------------ 경로

    def root_by_alias(self, alias: str) -> Path | None:
        """'downloads' 같은 별칭 → 허용 루트. 루트 폴더 이름으로 찾는다."""
        folder = ROOT_ALIASES.get(alias, alias)
        return next((r for r in self.roots if r.name.lower() == folder.lower()), None)

    def root_names(self) -> list[str]:
        return [a for a in ROOT_ALIASES if self.root_by_alias(a) is not None]

    def resolve(self, path: str, root: str | None = None) -> Path:
        """사용자/LLM이 준 경로를 검증된 절대 경로로. 허용 루트 밖이면 PathNotAllowedError.

        - 상대 경로는 root(별칭)의 하위로 본다. root가 없으면 거부.
        - UNC(\\\\server), 장치 경로(\\\\?\\), 대체 데이터 스트림(a.txt:x)은 거부.
        """
        raw = (path or "").strip().strip('"')
        if not raw:
            raise PathNotAllowedError("경로가 비어 있어요.")
        if raw.startswith(("\\\\", "//")) or _ADS.match(raw) or (":" in raw and not re.match(r"^[A-Za-z]:", raw)):
            raise PathNotAllowedError("네트워크·장치 경로나 특수 경로는 사용할 수 없어요.")
        p = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not p.is_absolute() and p.parts:
            # "downloads\\a.txt", "다운로드\\a.txt"처럼 맨 앞이 루트 이름이면 그 루트 기준 (LLM이 자주 이렇게 씀)
            head = p.parts[0].lower()
            alias = next((a for a, ko in ROOT_KO.items() if head in (a, ko, ROOT_ALIASES[a].lower())), None)
            if alias is not None and self.root_by_alias(alias) is not None:
                root, p = alias, Path(*p.parts[1:]) if len(p.parts) > 1 else Path(".")
        if not p.is_absolute():
            base = self.root_by_alias(root) if root else None
            if base is None:
                raise PathNotAllowedError("어느 폴더 기준인지 알 수 없어요. 문서·다운로드·바탕화면 중에서 알려 주세요.")
            p = base / p
        try:
            resolved = p.resolve(strict=False)
        except (OSError, RuntimeError) as e:
            raise PathNotAllowedError("경로를 확인할 수 없어요.") from e
        for bad in self.protected:
            if resolved == bad or bad in resolved.parents:
                raise PathNotAllowedError("시스템·프로그램 폴더는 건드릴 수 없어요.")
        if resolved.parent == resolved:  # 드라이브 루트 자체 (C:\)
            raise PathNotAllowedError("드라이브 전체는 다룰 수 없어요.")
        for r in self.roots:
            if resolved == r or r in resolved.parents:
                return resolved
        allowed = ", ".join(ROOT_KO.get(a, a) for a in self.root_names()) or "(없음)"
        raise PathNotAllowedError(f"허용된 폴더({allowed}) 밖의 경로라 사용할 수 없어요.")

    def display(self, p: Path) -> str:
        """사용자에게 보여줄 경로 (루트 별칭 기준)."""
        for alias in self.root_names():
            r = self.root_by_alias(alias)
            if r is not None and (p == r or r in p.parents):
                rel = p.relative_to(r)
                return ROOT_KO.get(alias, alias) + ("" if str(rel) == "." else "\\" + str(rel))
        return str(p)
