"""ICM 컨텍스트 가드 (Claude Code PreToolUse 훅) — 코드 저장소용.

활성 스테이지(.icm/active_stage)가 있으면 그 스테이지의 CONTEXT.md 계약으로
Read / Glob / Grep / Edit / Write / Bash 호출을 검사한다.

  - 읽기: "## Do NOT load" 경로와, Inputs에 없는 다른 스테이지 파일을 차단.
          코드 폴더(app/, llm/ 등)와 _config/, _tools/ 는 읽기 허용.
  - 쓰기: 자기 스테이지 output/, .icm/, 그리고 "## Outputs"의 `Code:` 줄에 적힌
          경로(저장소 루트 기준)에만 허용.
  - Bash: 명령 문자열에 다른 스테이지 경로나 Do NOT load 경로가 보이면 차단.

계약 경로 해석: `Code` 로 시작하는 라벨, 그리고 stages/ _config _tools 로 시작하는
경로는 루트 기준. 그 외(../, references/ 등)는 스테이지 폴더 기준.

활성 스테이지가 없으면 아무것도 막지 않는다 (라우터/사람 세션용).
stdin: 훅 JSON. stdout: 차단 시 permissionDecision=deny JSON. 항상 exit 0.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

READ_TOOLS = {"Read", "Glob", "Grep"}
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
STAGE_RE = re.compile(r"stages[\\/](\d{2}_[\w-]+)")
AGENT_RE = re.compile(r"icm-(\d{2})-[\w-]+")
TOKEN_RE = re.compile(r"[^\s,()]+")
FILE_LIKE = re.compile(r"^\.?[\w.\-*]*\.[A-Za-z*]{1,10}$")
ROOT_PREFIXES = ("stages/", "_config", "_tools", "CLAUDE.md", "CONTEXT.md")


# --------------------------------------------------------------------------- util

def norm(p: Path | str) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def under(path: str, prefix: str) -> bool:
    path, prefix = norm(path), norm(prefix)
    return path == prefix or path.startswith(prefix + os.sep)


def project_root(payload: dict) -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env)
    cwd = Path(payload.get("cwd") or os.getcwd())
    for cand in (cwd, *cwd.parents):
        if (cand / "CLAUDE.md").exists() and (cand / "stages").is_dir():
            return cand
    return cwd


def state_file(root: Path) -> Path:
    return root / ".icm" / "active_stage"


def read_active_stage(root: Path) -> str:
    try:
        return state_file(root).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def write_active_stage(root: Path, stage: str) -> None:
    f = state_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(stage, encoding="utf-8")


def deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "[ICM guard] " + reason,
        }
    }, ensure_ascii=False))
    sys.exit(0)


# --------------------------------------------------------------------------- contract

class Rule:
    """경로 규칙 하나. kind: dir(폴더 prefix) / glob(잘린 prefix) / file(정확히 일치)."""

    def __init__(self, path: Path, raw: str) -> None:
        self.path = os.path.normpath(str(path))
        self.kind = "glob" if "*" in raw else ("dir" if raw.endswith("/") else "file")

    def match(self, target: str) -> bool:
        if self.kind == "glob":
            return norm(target).startswith(norm(self.path))
        if self.kind == "dir":
            return under(target, self.path)
        # file 규칙: 정확히 같거나, 확장자 없는 이름이면 폴더로도 취급
        return norm(target) == norm(self.path) or under(target, self.path)


def path_tokens(body: str) -> list[str]:
    out = []
    for tok in TOKEN_RE.findall(body):
        tok = tok.rstrip(".;")
        if not tok or tok.startswith(("http", "->", "§")):
            continue
        if "/" in tok or FILE_LIKE.match(tok):
            out.append(tok)
    return out


def parse_contract(stage_dir: Path, root: Path) -> dict[str, list[Rule]]:
    """CONTEXT.md → {'allowed': 읽기 허용, 'forbidden': 차단, 'writable': 쓰기 허용}."""
    rules: dict[str, list[Rule]] = {"allowed": [], "forbidden": [], "writable": []}
    try:
        text = (stage_dir / "CONTEXT.md").read_text(encoding="utf-8")
    except OSError:
        return rules
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        if not line.strip().startswith("-"):
            continue
        body = line.strip()[1:].strip()
        label = ""
        if ":" in body and not body.startswith(("http", "C:", "D:")):
            label, body = (s.strip() for s in body.split(":", 1))
        code = label.lower().startswith("code")
        if section.startswith("outputs") and not code:
            continue  # 문서 산출물(-> output/)은 output/ 규칙으로 이미 허용
        for tok in path_tokens(body):
            base = tok.split("*", 1)[0]
            if not base:
                continue
            if code or tok.startswith(ROOT_PREFIXES):
                resolved = root / tok.split("*", 1)[0]
            else:
                resolved = stage_dir / tok.split("*", 1)[0]
            rule = Rule(resolved, tok)
            if section.startswith("inputs"):
                rules["allowed"].append(rule)
            elif section.startswith("do not load"):
                rules["forbidden"].append(rule)
            elif section.startswith("outputs"):
                rules["writable"].append(rule)
    return rules


def first_match(target: str, rules: list[Rule]) -> Rule | None:
    return next((r for r in rules if r.match(target)), None)


# --------------------------------------------------------------------------- checks

def check_read(target: str, root: Path, stage: str, rules: dict[str, list[Rule]]) -> None:
    if not under(target, str(root)):
        return  # 프로젝트 밖(스크래치패드 등)은 간섭하지 않는다
    hit = first_match(target, rules["forbidden"])
    if hit:
        deny(f"{stage}의 Do NOT load 경로입니다: {os.path.relpath(hit.path, root)}. "
             f"stages/{stage}/CONTEXT.md의 Inputs만 읽으세요.")
    if first_match(target, rules["allowed"]) or under(target, str(root / "stages" / stage)):
        return
    m = STAGE_RE.search(target)
    if m and m.group(1) != stage:
        deny(f"다른 스테이지({m.group(1)})의 파일입니다. 현재 활성 스테이지는 {stage}입니다. "
             f"필요하면 CONTEXT.md Inputs에 추가하세요.")
    if under(target, str(root / "stages")) and norm(target) != norm(root / "stages"):
        deny(f"stages/ 아래 경로지만 {stage}의 Inputs에 없습니다: {os.path.relpath(target, root)}")


def check_write(target: str, root: Path, stage: str, rules: dict[str, list[Rule]]) -> None:
    if not under(target, str(root)):
        return
    if under(target, str(root / "stages" / stage / "output")) or under(target, str(root / ".icm")):
        return
    if first_match(target, rules["writable"]):
        return
    allowed = ", ".join(os.path.relpath(r.path, root).replace("\\", "/") for r in rules["writable"])
    deny(f"{stage}에서 쓸 수 없는 경로입니다: {os.path.relpath(target, root)}. "
         f"허용: stages/{stage}/output/, {allowed or '(Code 경로 없음)'}")


def check_bash(cmd: str, root: Path, stage: str, rules: dict[str, list[Rule]]) -> None:
    allowed_paths = " ".join(r.path for r in rules["allowed"])
    for m in STAGE_RE.finditer(cmd):
        if m.group(1) == stage or m.group(1) in allowed_paths:
            continue
        deny(f"Bash 명령이 다른 스테이지({m.group(1)})를 참조합니다. 현재 활성 스테이지는 {stage}입니다.")
    flat = cmd.replace("\\", "/")
    for r in rules["forbidden"]:
        rel = os.path.relpath(r.path, root).replace("\\", "/")
        if rel and rel != "." and rel in flat:
            deny(f"Bash 명령이 Do NOT load 경로({rel})를 참조합니다.")


# --------------------------------------------------------------------------- subagent events

def find_agent_stage(payload: dict, root: Path) -> str:
    """페이로드 안의 icm-NN-<name> 에이전트 이름을 stages/NN_* 폴더로 바꾼다."""
    m = AGENT_RE.search(json.dumps(payload, ensure_ascii=False))
    if not m:
        return ""
    for d in sorted((root / "stages").glob(f"{m.group(1)}_*")):
        if d.is_dir():
            return d.name
    return ""


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        sys.exit(0)
    root = project_root(payload)
    mode = sys.argv[1] if len(sys.argv) > 1 else "pretool"

    if mode == "subagent-start":
        stage = find_agent_stage(payload, root)
        if stage:
            write_active_stage(root, stage)
        sys.exit(0)

    if mode == "subagent-stop":
        if find_agent_stage(payload, root):
            try:
                state_file(root).unlink()
            except OSError:
                pass
        sys.exit(0)

    stage = read_active_stage(root)
    if not stage or not (root / "stages" / stage).is_dir():
        sys.exit(0)

    tool = payload.get("tool_name", "")
    tin = payload.get("tool_input", {}) or {}
    rules = parse_contract(root / "stages" / stage, root)
    cwd = Path(payload.get("cwd") or root)

    if tool in READ_TOOLS:
        target = tin.get("file_path") or tin.get("path") or str(cwd)
        if not os.path.isabs(target):
            target = str(cwd / target)
        check_read(target, root, stage, rules)
    elif tool in WRITE_TOOLS:
        target = tin.get("file_path") or tin.get("notebook_path") or ""
        if target:
            if not os.path.isabs(target):
                target = str(cwd / target)
            check_write(target, root, stage, rules)
    elif tool == "Bash":
        check_bash(tin.get("command", ""), root, stage, rules)
    sys.exit(0)


if __name__ == "__main__":
    main()
