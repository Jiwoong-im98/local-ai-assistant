"""실사용 점검 보고서 (v1.0 완성 기준 ⑤: exe를 2~3일 써서 멈춤·데이터 손실·엉뚱한 실행이 없는지).

    .venv\\Scripts\\python tests\\usage_check.py                    # exe 데이터 (%LOCALAPPDATA%\\Gora\\data)
    .venv\\Scripts\\python tests\\usage_check.py --since 2026-12-16
    .venv\\Scripts\\python tests\\usage_check.py --list             # 도구 실행 목록(시각·이름·결과)도
    .venv\\Scripts\\python tests\\usage_check.py --data data        # 소스 실행 데이터

읽기만 한다 (DB는 읽기 전용으로 연다). 대화·기억·문서 내용과 도구 인자는 출력하지 않는다.
나오는 것: 실행 횟수·비정상 종료, 경고·오류 종류, 턴 시간, 도구 이름·결과·승인, DB 무결성과 개수 변화.
개수 변화를 비교하려고 지난번 개수를 데이터 폴더의 usage_check_last.json 에 남긴다 (개수만).
기록(시작·종료·턴 시간)은 12-15 빌드부터 남는다: app/main.py log_session_start, core/assistant.py '턴 끝'.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ (\w+) (\S+) (.*)$")
TURN = re.compile(r"턴 끝: (\w+) (\w+) ([\d.]+)s 도구 (\d+)개")
VOICE = re.compile(r"음성 턴: 인식 ([\d.]+)s, 첫 소리 (?:([\d.]+)s|-)")
SLOW_TURN_S = 20.0
COUNT_TABLES = ["conversations", "messages", "memories", "task_history", "doc_files"]
BAD_OUTCOMES = ("failed", "error", "timeout", "unknown_tool", "invalid_args")


def default_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Gora" / "data"


@dataclass
class LogReport:
    starts: list[str] = field(default_factory=list)
    exits: list[str] = field(default_factory=list)
    abnormal: list[str] = field(default_factory=list)      # 다음 시작(또는 로그 끝) 전에 종료 기록이 없는 실행
    running_now: str | None = None                         # 마지막 실행이 아직 켜져 있음
    problems: dict[str, list[str]] = field(default_factory=dict)   # "LEVEL 모듈" → 시각들
    turns: list[tuple[str, str, str, float, int]] = field(default_factory=list)  # 시각, 방식, 상태, 초, 도구 수
    voice: list[tuple[float, float | None]] = field(default_factory=list)       # 인식 초, 첫 소리 초


def read_log_lines(log_dir: Path) -> list[str]:
    """회전된 로그(assistant.log.3 … .1)부터 지금 파일까지 시간 순서로."""
    rotated = [p for p in log_dir.glob("assistant.log.*") if p.suffix[1:].isdigit()]
    files = sorted(rotated, key=lambda p: -int(p.suffix[1:])) + [log_dir / "assistant.log"]
    lines: list[str] = []
    for f in files:
        if f.exists():
            lines += f.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines


def parse_log(lines: list[str], since: str = "", alive: bool = False) -> LogReport:
    r = LogReport()
    open_start: str | None = None
    for raw in lines:
        m = LINE.match(raw)
        if not m:
            continue                       # traceback 같은 이어지는 줄
        ts, level, name, msg = m.groups()
        if ts < since:
            continue
        if msg.startswith("고라 시작"):
            if open_start is not None:
                r.abnormal.append(open_start)
            open_start = ts
            r.starts.append(ts)
        elif msg.startswith("고라 종료"):
            r.exits.append(ts)
            open_start = None
        if level in ("WARNING", "ERROR", "CRITICAL"):
            r.problems.setdefault(f"{level} {name}", []).append(ts)
        if t := TURN.search(msg):
            r.turns.append((ts, t.group(1), t.group(2), float(t.group(3)), int(t.group(4))))
        if v := VOICE.search(msg):
            r.voice.append((float(v.group(1)), float(v.group(2)) if v.group(2) else None))
    if open_start is not None:
        if alive:
            r.running_now = open_start
        else:
            r.abnormal.append(open_start)
    return r


def gora_running() -> bool:
    try:
        import psutil
    except ImportError:
        return False
    return any((p.info.get("name") or "").lower() == "gora.exe" for p in psutil.process_iter(["name"]))


def db_report(db_path: Path, since: str = "") -> dict:
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        return {"integrity": con.execute("PRAGMA integrity_check").fetchone()[0],
                "schema": con.execute("SELECT MAX(version) FROM schema_version").fetchone()[0],
                "counts": {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES},
                "tools": con.execute("SELECT started_at, tool_name, outcome, approved, duration_ms FROM task_history "
                                     "WHERE started_at >= ? ORDER BY started_at", (since or "0",)).fetchall()}
    finally:
        con.close()


def count_drops(now: dict[str, int], last: dict) -> list[str]:
    out = []
    for t, n in now.items():
        before = last.get("counts", {}).get(t)
        if before is not None and n < before:
            out.append(f"{t}: {before} → {n} (줄었음. 직접 지운 것이 아니면 데이터 손실 의심)")
    return out


def _s(v: float) -> str:
    return f"{v:.1f}초"


def _tally(items) -> str:
    counts: dict[str, int] = {}
    for x in items:
        counts[x] = counts.get(x, 0) + 1
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))


def build_report(data: Path, since: str = "", alive: bool = False, save: bool = True) -> str:
    out = [f"# 고라 실사용 점검 ({data})" + (f", {since} 이후" if since else ""), ""]
    lg = parse_log(read_log_lines(data / "logs"), since, alive)

    out.append("## 1. 실행·종료")
    out.append(f"- 실행 {len(lg.starts)}번, 정상 종료 {len(lg.exits)}번")
    if lg.abnormal:
        out.append(f"- ⚠ 종료 기록 없이 끝난 실행 {len(lg.abnormal)}번 (강제 종료·멈춤·PC 끄기 등): " + ", ".join(lg.abnormal))
    elif lg.starts:
        out.append("- 비정상 종료 없음")
    if lg.running_now:
        out.append(f"- 지금 실행 중: {lg.running_now}부터")
    if not lg.starts:
        out.append("- 시작 기록이 없습니다 (12-15 빌드부터 남습니다)")

    out += ["", "## 2. 경고·오류 (종류·횟수)"]
    if lg.problems:
        for k, times in sorted(lg.problems.items(), key=lambda kv: -len(kv[1])):
            out.append(f"- {k}: {len(times)}번 (처음 {times[0]}, 마지막 {times[-1]})")
    else:
        out.append("- 없음")

    out += ["", "## 3. 턴 시간"]
    if lg.turns:
        secs = [t[3] for t in lg.turns]
        out.append(f"- {len(secs)}턴 ({_tally(t[1] for t in lg.turns)}), 결과: {_tally(t[2] for t in lg.turns)}")
        # inclusive: 표본 범위 안에서만 (기본 exclusive는 턴이 적으면 최대보다 큰 값을 냄, 12-16 5턴에서 21.4초 > 최대 17.5초)
        slow5 = statistics.quantiles(secs, n=20, method="inclusive")[-1] if len(secs) >= 2 else secs[0]
        out.append(f"- 걸린 시간: 가운데 {_s(statistics.median(secs))}, 느린 5% {_s(slow5)}, 최대 {_s(max(secs))}")
        slow = [t for t in lg.turns if t[3] >= SLOW_TURN_S]
        if slow:
            out.append(f"- ⚠ {SLOW_TURN_S:.0f}초 넘은 턴 {len(slow)}개: " + ", ".join(f"{t[0]} ({_s(t[3])})" for t in slow[:10]))
    else:
        out.append("- 턴 기록 없음")
    if lg.voice:
        stt = [v[0] for v in lg.voice]
        first = [v[1] for v in lg.voice if v[1] is not None]
        out.append(f"- 음성 {len(stt)}턴: 인식 가운데 {_s(statistics.median(stt))}"
                   + (f", 첫 소리 가운데 {_s(statistics.median(first))}" if first else ""))

    out += ["", "## 4. 도구 실행 (이름·결과만. 인자·내용은 표시하지 않음)"]
    db_path = data / "assistant.db"
    if not db_path.exists():
        out.append(f"- DB 없음: {db_path}")
        return "\n".join(out)
    db = db_report(db_path, since)
    tools = db["tools"]
    if tools:
        names: dict[str, list[str]] = {}
        for _, name, outcome, _, _ in tools:
            names.setdefault(name, []).append(outcome)
        for name, oc in sorted(names.items(), key=lambda kv: -len(kv[1])):
            out.append(f"- {name}: {_tally(oc)}")
        asked = [t for t in tools if t[3] is not None]
        if asked:
            out.append(f"- 승인 요청 {len(asked)}번: 승인 {sum(t[3] == 1 for t in asked)}, "
                       f"거부·시간 초과 {sum(t[3] == 0 for t in asked)}")
        bad = [t for t in tools if t[2] in BAD_OUTCOMES]
        if bad:
            out.append(f"- ⚠ 실패·오류 {len(bad)}건:")
            out += [f"  - {t[0][:19]} {t[1]} → {t[2]}" for t in bad[:20]]
        out.append("- 메모한 '엉뚱한 실행' 시각과 맞춰 볼 때는 `--list`로 전체 목록(시각·도구·결과)을 봅니다.")
    else:
        out.append("- 도구 실행 없음")

    out += ["", "## 5. 데이터"]
    out.append(f"- DB 무결성: {db['integrity']}, 스키마 {db['schema']}")
    out.append("- 개수: " + ", ".join(f"{k} {v}" for k, v in db["counts"].items()))
    last_file = data / "usage_check_last.json"
    try:
        last = json.loads(last_file.read_text(encoding="utf-8")) if last_file.exists() else None
    except (OSError, ValueError):
        last = None
    if last is None:
        out.append("- 첫 점검: 다음 점검부터 개수가 줄었는지 비교합니다")
    else:
        drops = count_drops(db["counts"], last)
        out += [f"- ⚠ {d}" for d in drops] or ["- 지난 점검보다 줄어든 것 없음"]
    if save:
        last_file.write_text(json.dumps({"counts": db["counts"]}), encoding="utf-8")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="고라 실사용 점검 보고서 (읽기 전용, 내용은 출력하지 않음)")
    ap.add_argument("--data", type=Path, default=None, help="데이터 폴더 (기본: exe 데이터)")
    ap.add_argument("--since", default="", help="이 날짜(YYYY-MM-DD) 이후만")
    ap.add_argument("--list", action="store_true", help="도구 실행 목록(시각·이름·결과·승인) 전부")
    ap.add_argument("--no-save", action="store_true", help="이번 개수를 저장하지 않음")
    a = ap.parse_args(argv)
    data = a.data or default_data_dir()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(build_report(data, a.since, alive=gora_running(), save=not a.no_save))
    if a.list and (data / "assistant.db").exists():
        print("\n## 도구 실행 목록")
        for ts, name, outcome, approved, ms in db_report(data / "assistant.db", a.since)["tools"]:
            print(f"- {ts[:19]} {name} → {outcome}{ {1: ' 승인', 0: ' 거부'}.get(approved, '') } ({ms or 0}ms)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
