"""허용 루트 안의 파일 검색·복사·이동 (FR-34, FR-35).

- 모든 경로는 Allowlist.resolve()로 검증한다 (루트 밖·UNC·대체 스트림 거부).
- 복사·이동은 medium(승인). 대상이 이미 있으면 덮어쓰지 않고 실패로 알린다
  (덮어쓰기는 PRD상 high인데, 현재 Tool 위험도는 고정값이라 덮어쓰기 기능 자체를 두지 않음 — tool-list.md).
- 파일만 다룬다. 폴더 통째 복사·이동(대량 작업)은 지원하지 않는다.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Literal

from pydantic import Field, create_model

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec
from security.allowlist import ROOT_KO, Allowlist, PathNotAllowedError
from security.policy import BLOCKED_EXTENSIONS

MAX_SCAN = 20_000      # 검색 시 살펴볼 최대 항목 수
MAX_DEPTH = 6
SEARCH_TIME_S = 5.0


def search(allow: Allowlist, root_alias: str, query: str, limit: int) -> tuple[list[Path], bool]:
    """이름에 query가 들어간 파일·폴더 (대소문자 무시). (결과, 중간에 멈췄는지)."""
    root = allow.root_by_alias(root_alias)
    if root is None:
        return [], False
    q = query.lower()
    found: list[Path] = []
    scanned, truncated = 0, False
    deadline = time.monotonic() + SEARCH_TIME_S
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as it:
                for e in it:
                    scanned += 1
                    if scanned > MAX_SCAN or time.monotonic() > deadline:
                        return found, True
                    if e.name.startswith((".", "$")):
                        continue
                    if q in e.name.lower():
                        found.append(Path(e.path))
                        if len(found) >= limit:
                            return found, True
                    try:
                        # 정션·심볼릭 링크는 따라가지 않는다 (루트 밖으로 나갈 수 있음)
                        if e.is_dir(follow_symlinks=False) and not e.is_symlink() and depth < MAX_DEPTH:
                            stack.append((Path(e.path), depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return found, truncated


def make_specs(allow: Allowlist, content_hint: bool = False) -> list[ToolSpec]:
    """content_hint: 내 문서 검색(search_documents)이 있으면, 이름으로 못 찾았을 때 그쪽을 알려 준다."""
    roots = tuple(allow.root_names())
    if not roots:
        return []
    roots_ko = ", ".join(f"{r}={ROOT_KO[r]}" for r in roots)
    RootLit = Literal[roots]  # type: ignore[valid-type]

    SearchArgs = create_model(
        "SearchFilesArgs", __base__=ToolArgs,
        query=(str, Field(min_length=1, max_length=100, description="파일 이름에 들어간 글자 (확장자 포함 가능)")),
        root=(RootLit, Field(description=f"검색할 폴더: {roots_ko}")),
        limit=(int, Field(default=10, ge=1, le=30, description="최대 결과 수")))

    TransferArgs = create_model(
        "TransferFileArgs", __base__=ToolArgs,
        source=(str, Field(min_length=1, max_length=500, description="원본 파일 경로 (절대 경로 또는 root 기준 상대 경로)")),
        destination=(str, Field(min_length=1, max_length=500, description="대상 폴더 또는 파일 경로")),
        root=(RootLit | None, Field(default=None, description=f"상대 경로의 기준 폴더: {roots_ko}")))

    def search_files(a) -> ToolResult:
        found, truncated = search(allow, a.root, a.query, a.limit)
        where = ROOT_KO.get(a.root, a.root)
        if not found:
            hint = (" 파일 이름만 찾았어요. 주제·내용으로 찾으려면 search_documents를 쓰세요." if content_hint else "")
            return ToolResult(True, True, f"{where}에서 '{a.query}'이(가) 들어간 파일을 찾지 못했어요.{hint}",
                              {"count": 0, "results": []})
        shown = [allow.display(p) for p in found]
        more = " (일부만 표시)" if truncated else ""
        return ToolResult(True, True, f"{where}에서 {len(found)}개를 찾았어요{more}: " + ", ".join(shown[:5]),
                          {"count": len(found), "results": shown, "truncated": truncated})

    def _plan(a) -> tuple[Path, Path]:
        src = allow.resolve(a.source, a.root)
        dst = allow.resolve(a.destination, a.root)
        if not src.exists():
            raise PathNotAllowedError(f"원본 '{allow.display(src)}'이(가) 없어요.")
        if not src.is_file():
            raise PathNotAllowedError("폴더는 옮기거나 복사할 수 없어요. 파일만 가능해요.")
        if dst.is_dir():
            dst = dst / src.name
        for p in (src, dst):
            if p.suffix.lower() in BLOCKED_EXTENSIONS:
                raise PathNotAllowedError(f"실행 파일·시스템 파일({p.suffix})은 안전을 위해 다루지 않아요.")
        if dst == src:
            raise PathNotAllowedError("원본과 대상이 같아요.")
        if dst.exists():
            raise PathNotAllowedError(f"'{allow.display(dst)}'이(가) 이미 있어요. 덮어쓰기는 지원하지 않아요.")
        if not dst.parent.is_dir():
            raise PathNotAllowedError(f"대상 폴더 '{allow.display(dst.parent)}'이(가) 없어요.")
        return src, dst

    def _summary(verb: str):
        def f(a) -> str:
            try:
                src, dst = _plan(a)
                return f"{allow.display(src)} → {allow.display(dst)} {verb}"
            except PathNotAllowedError as e:
                return f"{a.source} → {a.destination} {verb} (확인 필요: {e.message})"
        return f

    def transfer(a, move: bool) -> ToolResult:
        verb = "이동" if move else "복사"
        try:
            src, dst = _plan(a)
        except PathNotAllowedError as e:
            return ToolResult(False, True, f"{verb}하지 않았어요: {e.message}")
        size = src.stat().st_size
        try:
            if move:
                shutil.move(str(src), str(dst))
            else:
                shutil.copy2(str(src), str(dst))
        except OSError as e:
            return ToolResult(False, True, f"{verb} 중 오류가 났어요 ({type(e).__name__}).")
        ok = dst.is_file() and dst.stat().st_size == size and (not move or not src.exists())
        if not ok:
            return ToolResult(False, True, f"{verb}했지만 결과를 확인하지 못했어요.")
        return ToolResult(True, True, f"{allow.display(src)}을(를) {allow.display(dst)}(으)로 {verb}했어요.",
                          {"source": allow.display(src), "destination": allow.display(dst)})

    return [
        ToolSpec("search_files", f"허용된 폴더({roots_ko}) 안에서 이름으로 파일·폴더를 찾는다.",
                 SearchArgs, RiskLevel.LOW, search_files, SEARCH_TIME_S + 3),
        ToolSpec("copy_file", "허용된 폴더 안에서 파일 하나를 복사한다 (승인 필요, 덮어쓰기 안 함).",
                 TransferArgs, RiskLevel.MEDIUM, lambda a: transfer(a, False), 30, summary=_summary("복사")),
        ToolSpec("move_file", "허용된 폴더 안에서 파일 하나를 옮긴다 (승인 필요, 덮어쓰기 안 함).",
                 TransferArgs, RiskLevel.MEDIUM, lambda a: transfer(a, True), 30, summary=_summary("이동")),
    ]
