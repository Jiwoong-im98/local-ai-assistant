"""장시간 실행 측정 (spec §11.4 "장시간 실행 시 메모리 및 발열"). pytest가 모으지 않는 실행 스크립트.

    .venv\\Scripts\\python -m tests.soak_run --minutes 12 --out stages/08_release/output/soak.csv

텍스트(도구 포함)·음성(STT)·TTS 합성을 번갈아 반복하며 1분마다 앱 RSS, Ollama RSS(읽기만),
GPU 메모리·온도·전력을 기록한다. PC를 바꾸지 않도록 도구 백엔드는 가짜를 쓴다.
"""
from __future__ import annotations

import argparse
import csv
import gc
import os
import tempfile
import time
from pathlib import Path

import psutil

QUESTIONS = ["지금 몇 시야?", "볼륨 40으로 맞춰줘", "조금 더 올려줘", "메모장 열어줘", "오늘 저녁 메뉴 추천해줘",
             "파이썬이 뭔지 두 문장으로 설명해줘", "다음 곡", "음소거 해줘"]
VOICE = ["지금 몇 시야?", "볼륨 좀 줄여줘.", "계산기 열어줘."]


def gpu():
    try:
        import pynvml as nv
        nv.nvmlInit()
        h = nv.nvmlDeviceGetHandleByIndex(0)
        mem = nv.nvmlDeviceGetMemoryInfo(h)
        return {"gpu_mem_mb": round(mem.used / 2**20), "gpu_temp_c": nv.nvmlDeviceGetTemperature(h, 0),
                "gpu_power_w": round(nv.nvmlDeviceGetPowerUsage(h) / 1000, 1),
                "gpu_util": nv.nvmlDeviceGetUtilizationRates(h).gpu}
    except Exception:  # noqa: BLE001
        return {}


def ollama_rss():
    total = 0
    for p in psutil.process_iter(["name", "memory_info"]):
        if (p.info["name"] or "").lower().startswith("ollama"):
            total += p.info["memory_info"].rss
    return round(total / 2**20)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--out", default="soak.csv")
    args = ap.parse_args()

    from app.main import build_voice
    from tests.test_e2e import Env
    env = Env(Path(tempfile.mkdtemp()))
    voice = build_voice(env.cfg, env.assistant)
    voice.preload()
    clips = [voice.tts.synthesize(t) for t in VOICE]
    me = psutil.Process(os.getpid())

    rows, turns, errors, lat = [], 0, 0, []
    t0 = last = time.monotonic()
    end = t0 + args.minutes * 60

    def sample():
        r = {"min": round((time.monotonic() - t0) / 60, 1), "turns": turns, "errors": errors,
             "app_rss_mb": round(me.memory_info().rss / 2**20), "ollama_rss_mb": ollama_rss(),
             "cpu_pct": psutil.cpu_percent(None), "avg_turn_s": round(sum(lat[-20:]) / max(len(lat[-20:]), 1), 2),
             **gpu()}
        rows.append(r)
        print(r, flush=True)

    psutil.cpu_percent(None)
    sample()
    i = 0
    while time.monotonic() < end:
        if i % 10 == 0:
            env.assistant.new_conversation()  # 문맥이 무한히 길어지지 않게 (실사용과 비슷하게)
        s = time.perf_counter()
        try:
            if i % 4 == 3:
                voice.process(clips[i % len(clips)], speak=False)
            else:
                env.assistant.send_text(QUESTIONS[i % len(QUESTIONS)])
            if i % 5 == 0:
                voice.tts.synthesize("측정 중이에요. 문장을 하나 합성합니다.")
        except Exception as e:  # noqa: BLE001
            errors += 1
            print("오류", type(e).__name__, e, flush=True)
        lat.append(time.perf_counter() - s)
        turns += 1
        i += 1
        if time.monotonic() - last >= 60:
            gc.collect()
            sample()
            last = time.monotonic()
    sample()
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    env.db.close()
    print("저장:", args.out)


if __name__ == "__main__":
    main()
