"""로컬 LLM 성능·품질 실측 (TRD §12).

  .venv\\Scripts\\python _tools\\bench_llm.py --models qwen3:4b qwen3:1.7b --runs 5

모델 × think 모드마다:
  1) 모든 모델 언로드 → 콜드 요청 1회 (로드 시간)
  2) 한국어 프롬프트 N개로 웜 요청 (스트리밍: 첫 토큰, tok/s)
  3) 요청 중 VRAM(NVML)·시스템 RAM(psutil)·Ollama GPU 적재 비율(/api/ps) 최대값
결과: stages/01_env_llm/output/benchmark.md (+ benchmark_raw.json)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import psutil  # noqa: E402

from app.config import load_config  # noqa: E402
from llm.errors import LLMError  # noqa: E402
from llm.ollama_client import ChatMessage, OllamaClient  # noqa: E402
from llm.prompt_manager import DEFAULT_SYSTEM_PROMPT  # noqa: E402

PROMPTS = [
    "파이썬에서 리스트와 튜플의 차이를 두 문장으로 설명해 주세요.",
    "내일 아침 7시에 일어나서 7시간 30분을 자려면 오늘 몇 시에 자야 하나요? 시간만 답해 주세요.",
    "회의에 10분 늦을 것 같다고 팀장님께 보낼 정중한 메시지를 한 문장으로 써 주세요.",
    "'메모장 열어줘'는 일반 대화인가요, PC 작업 요청인가요? '대화' 또는 '작업' 한 단어로만 답해 주세요.",
    "서울에서 부산까지 KTX로 대략 몇 시간 걸리나요? 짧게 답해 주세요.",
]
# 자동 확인 가능한 것만. 공백을 지운 응답에 후보 중 하나가 들어 있으면 정답.
EXPECT: list[tuple[str, ...] | None] = [
    None, ("11시30분", "23시30분", "23:30", "오후11시30분", "밤11시30분"), None, ("작업",), None]

HAN = re.compile(r"[一-鿿]")          # 한자(중국어 섞임 감지)
LATIN_WORD = re.compile(r"[A-Za-z]{4,}")      # 영어 단어 섞임 감지


# --------------------------------------------------------------------------- 자원 측정

class Sampler:
    """요청 중 VRAM·RAM 최대값을 0.2초마다 기록한다."""

    def __init__(self) -> None:
        self.vram_mb = 0.0
        self.ram_used_mb = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._nvml = None
        try:
            import pynvml
            pynvml.nvmlInit()
            self._nvml = (pynvml, pynvml.nvmlDeviceGetHandleByIndex(0))
        except Exception:  # noqa: BLE001
            pass

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._nvml:
                nv, h = self._nvml
                self.vram_mb = max(self.vram_mb, nv.nvmlDeviceGetMemoryInfo(h).used / 2**20)
            self.ram_used_mb = max(self.ram_used_mb, psutil.virtual_memory().used / 2**20)
            time.sleep(0.2)

    def __enter__(self) -> "Sampler":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()


def vram_now_mb() -> float | None:
    try:
        import pynvml
        pynvml.nvmlInit()
        return pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0)).used / 2**20
    except Exception:  # noqa: BLE001
        return None


def ollama_ps(host: str) -> list[dict]:
    try:
        return httpx.get(f"{host}/api/ps", timeout=5).json().get("models", [])
    except Exception:  # noqa: BLE001
        return []


def unload_all(client: OllamaClient, host: str) -> None:
    for m in ollama_ps(host):
        client.unload(m["name"])
    for _ in range(50):
        if not ollama_ps(host):
            return
        time.sleep(0.2)


def conditions() -> dict:
    batt = psutil.sensors_battery()
    try:
        plan = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True,
                              timeout=5).stdout.strip()
        plan = plan.split("(")[-1].rstrip(")") if "(" in plan else plan
    except Exception:  # noqa: BLE001
        plan = "unknown"
    return {
        "date": dt.datetime.now().isoformat(timespec="seconds"),
        "power_plugged": None if batt is None else batt.power_plugged,
        "power_plan": plan,
        "ram_total_gb": round(psutil.virtual_memory().total / 2**30, 1),
        "vram_baseline_mb": vram_now_mb(),
    }


# --------------------------------------------------------------------------- 실행

@dataclass
class Run:
    prompt_idx: int
    text: str
    first_token_ms: float | None
    wall_ms: float
    output_tokens: int
    tokens_per_s: float
    prompt_tokens: int
    prompt_ms: float
    thinking_chars: int
    foreign: bool
    expect_ok: bool | None


@dataclass
class Case:
    model: str
    think_requested: bool
    think_sent: bool
    num_ctx: int
    cold_load_ms: float = 0.0
    cold_wall_ms: float = 0.0
    vram_base_mb: float = 0.0  # 모든 모델 언로드 직후
    vram_peak_mb: float = 0.0
    ram_peak_mb: float = 0.0
    size_mb: float = 0.0
    size_vram_mb: float = 0.0
    runs: list[Run] = field(default_factory=list)
    error: str = ""


def run_case(host: str, model: str, think: bool, num_ctx: int) -> Case:
    client = OllamaClient(host, model, num_ctx=num_ctx, think=think, temperature=0.7,
                          keep_alive="10m", read_timeout_s=300)
    case = Case(model, think, client.effective_think(think), num_ctx)
    sys_msg = ChatMessage("system", DEFAULT_SYSTEM_PROMPT)
    try:
        unload_all(client, host)
        time.sleep(1)
        case.vram_base_mb = vram_now_mb() or 0.0
        with Sampler() as s:
            cold = client.chat([sys_msg, ChatMessage("user", "안녕하세요")])
            case.cold_load_ms = cold.stats.load_ms if cold.stats else 0
            case.cold_wall_ms = cold.stats.wall_ms if cold.stats else 0
            for m in ollama_ps(host):
                if m["name"] == model or m.get("model") == model:
                    case.size_mb = m.get("size", 0) / 2**20
                    case.size_vram_mb = m.get("size_vram", 0) / 2**20
            for i, prompt in enumerate(PROMPTS):
                r = client.chat([sys_msg, ChatMessage("user", prompt)], on_token=lambda t: None)
                st = r.stats
                expect = EXPECT[i]
                case.runs.append(Run(
                    prompt_idx=i, text=r.text.strip(),
                    first_token_ms=st.first_token_ms if st else None,
                    wall_ms=st.wall_ms if st else 0, output_tokens=st.output_tokens if st else 0,
                    tokens_per_s=st.tokens_per_s if st else 0,
                    prompt_tokens=st.prompt_tokens if st else 0, prompt_ms=st.prompt_ms if st else 0,
                    thinking_chars=len(r.thinking),
                    foreign=bool(HAN.search(r.text) or LATIN_WORD.search(r.text)),
                    expect_ok=None if expect is None else any(e in r.text.replace(" ", "") for e in expect),
                ))
                print(f"  [{model} think={think}] #{i} {st.wall_ms if st else 0:.0f}ms "
                      f"{st.tokens_per_s if st else 0:.1f}tok/s → {r.text.strip()[:50]!r}", flush=True)
        case.vram_peak_mb, case.ram_peak_mb = s.vram_mb, s.ram_used_mb
    except LLMError as e:
        case.error = e.user_message
        print(f"  [{model}] 오류: {e.user_message}")
    return case


# --------------------------------------------------------------------------- 보고서

def med(values: list[float]) -> float:
    vals = [v for v in values if v is not None]
    return statistics.median(vals) if vals else 0.0


def report(cases: list[Case], cond: dict) -> str:
    lines = [
        "# Phase 1 LLM 벤치마크",
        cond["date"][:10],
        "",
        "## 측정 조건",
        f"- 일시: {cond['date']}",
        f"- 전원 연결: {cond['power_plugged']} · 전원 관리 옵션: {cond['power_plan']}",
        f"- RAM {cond['ram_total_gb']}GB · 모델 언로드 상태 VRAM 사용: 케이스별 기준값 기록 (raw json)",
        f"- num_ctx {cases[0].num_ctx if cases else '-'} · temperature 0.7 · 웜 요청 {len(PROMPTS)}개 (프롬프트별 1회)",
        "- 첫 토큰·전체 시간은 클라이언트 측정(스트리밍). tok/s는 Ollama eval 통계. 값은 중앙값.",
        "- VRAM·RAM은 요청 중 시스템 전체 최대값 (다른 프로그램 포함).",
        "",
        "## 결과",
        "",
        "| 모델 | think 요청→전송 | 콜드 로드 | GPU 적재 | 첫 토큰 | 전체 | 생성 tok/s | 출력 tok | 생각 글자 | VRAM 최대 (모델 증가분) | RAM 최대 | 외국어 섞임 | 자동 확인 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        if c.error:
            lines.append(f"| {c.model} | {c.think_requested}→{c.think_sent} | 오류: {c.error} |" + " |" * 10)
            continue
        gpu = f"{c.size_vram_mb / c.size_mb * 100:.0f}% ({c.size_mb / 1024:.1f}GB)" if c.size_mb else "-"
        checks = [r.expect_ok for r in c.runs if r.expect_ok is not None]
        lines.append(
            f"| {c.model} | {c.think_requested}→{c.think_sent} | {c.cold_load_ms / 1000:.1f}s | {gpu} | "
            f"{med([r.first_token_ms for r in c.runs]) / 1000:.2f}s | {med([r.wall_ms for r in c.runs]) / 1000:.2f}s | "
            f"{med([r.tokens_per_s for r in c.runs]):.1f} | {med([r.output_tokens for r in c.runs]):.0f} | "
            f"{med([r.thinking_chars for r in c.runs]):.0f} | {c.vram_peak_mb:.0f}MiB (+{c.vram_peak_mb - c.vram_base_mb:.0f}) | {c.ram_peak_mb / 1024:.1f}GB | "
            f"{sum(r.foreign for r in c.runs)}/{len(c.runs)} | {sum(checks)}/{len(checks)} |")
    lines += ["", "## 응답 샘플", ""]
    for i, p in enumerate(PROMPTS):
        lines.append(f"**Q{i + 1}. {p}**" + (f" (기대: {' / '.join(EXPECT[i])})" if EXPECT[i] else ""))
        lines.append("")
        for c in cases:
            if c.error or i >= len(c.runs):
                continue
            text = c.runs[i].text.replace("\n", " ")
            lines.append(f"- `{c.model}` think={c.think_sent}: {text[:200]}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    cfg = load_config()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=["qwen3:4b", "qwen3:1.7b"])
    ap.add_argument("--think", nargs="+", choices=["off", "on"], default=["off", "on"])
    ap.add_argument("--num-ctx", type=int, default=cfg.llm_num_ctx)
    ap.add_argument("--out", type=Path, default=ROOT / "stages/01_env_llm/output/benchmark.md")
    args = ap.parse_args()

    cond = conditions()
    cases: list[Case] = []
    for model in args.models:
        probe = OllamaClient(cfg.ollama_host, model)
        values = probe.think_values() or [False]
        seen: set[bool] = set()
        for mode in args.think:
            want = mode == "on"
            sent = probe.effective_think(want)
            if want and True not in values:
                continue  # thinking 미지원 모델
            if sent in seen:
                continue  # thinking 전용 모델: off 요청도 on으로 보내지므로 한 번만
            seen.add(sent)
            print(f"== {model} think={want} (전송 {sent})", flush=True)
            cases.append(run_case(cfg.ollama_host, model, want, args.num_ctx))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report(cases, cond), encoding="utf-8")
    raw = {"conditions": cond, "prompts": PROMPTS, "cases": [asdict(c) for c in cases]}
    args.out.with_name("benchmark_raw.json").write_text(
        json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {args.out}")


if __name__ == "__main__":
    main()
