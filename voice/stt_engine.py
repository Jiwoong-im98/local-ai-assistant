"""음성 인식 — faster-whisper (engine-selection.md).

GPU(large-v3-turbo, int8_float16) 우선, 안 되면 CPU(small, int8)로 자동 전환한다.

평가 중 발견한 문제 대응:
- CUDA Toolkit 없이 pip 휠(nvidia-cublas-cu12, nvidia-cudnn-cu12)의 DLL을 쓰려면 DLL 폴더를 PATH에 넣어야 한다.
- DLL이 없을 때 GPU 인코딩이 오류 없이 멈춘 적이 있다 → 1초 무음으로 워밍업을 시간 제한 안에 끝내야 GPU를 쓴다.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from voice.audio import STT_SAMPLE_RATE, AudioClip, STTError, Transcript

log = logging.getLogger(__name__)

REQUIRED_GPU_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll")
_dll_paths_added = False


def nvidia_dll_dirs() -> list[Path]:
    """가상환경에 설치된 nvidia-* 휠의 bin 폴더들."""
    dirs: list[Path] = []
    for base in map(Path, sys.path):
        nv = base / "nvidia"
        if nv.is_dir():
            dirs += [d for d in nv.glob("*/bin") if d.is_dir()]
    return dirs


def add_nvidia_dll_paths() -> list[Path]:
    """nvidia 휠 DLL 폴더를 PATH와 DLL 검색 경로에 추가한다 (한 번만)."""
    global _dll_paths_added
    dirs = nvidia_dll_dirs()
    if not _dll_paths_added and dirs:
        os.environ["PATH"] = os.pathsep.join(str(d) for d in dirs) + os.pathsep + os.environ.get("PATH", "")
        for d in dirs:
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(d))
        _dll_paths_added = True
    return dirs


def missing_gpu_dlls() -> list[str]:
    """로드할 수 없는 필수 GPU DLL 이름 목록 (Windows 전용 검사)."""
    if os.name != "nt":
        return []
    add_nvidia_dll_paths()
    missing = []
    for name in REQUIRED_GPU_DLLS:
        try:
            ctypes.WinDLL(name)
        except OSError:
            missing.append(name)
    return missing


def run_with_timeout(fn: Callable[[], Any], timeout_s: float) -> tuple[bool, Any]:
    """fn을 데몬 스레드에서 실행. (제한 안에 끝남, 결과 또는 예외)."""
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        return False, TimeoutError(f"{timeout_s}s 안에 끝나지 않음")
    return "error" not in box, box.get("error", box.get("value"))


class WhisperSTT:
    """Transcribe Korean speech. Loads the model lazily on first use, or eagerly with `load()`."""

    def __init__(self, model: str = "large-v3-turbo", *, device: str = "auto",
                 gpu_compute: str = "int8_float16", cpu_model: str = "small", cpu_compute: str = "int8",
                 cpu_threads: int = 8, beam_size: int = 1, language: str = "ko",
                 warmup_timeout_s: float = 90.0, model_factory: Callable[..., Any] | None = None,
                 gpu_check: Callable[[], list[str]] | None = None) -> None:
        self.model_name = model
        self.device_pref = device
        self.gpu_compute = gpu_compute
        self.cpu_model = cpu_model
        self.cpu_compute = cpu_compute
        self.cpu_threads = cpu_threads
        self.beam_size = beam_size
        self.language = language
        self.warmup_timeout_s = warmup_timeout_s
        self._factory = model_factory
        self._gpu_check = gpu_check or missing_gpu_dlls
        self._model: Any = None
        self._lock = threading.Lock()
        self.device: str = ""  # 실제 사용 중: "cuda:<모델>" 또는 "cpu:<모델>"
        self.fallback_reason: str = ""

    def _create(self, name: str, device: str, compute: str) -> Any:
        if self._factory is not None:
            return self._factory(name, device=device, compute_type=compute)
        from faster_whisper import WhisperModel
        kw = dict(device=device, compute_type=compute, cpu_threads=self.cpu_threads if device == "cpu" else 0)
        try:
            # 받아 둔 모델이 있으면 인터넷(Hugging Face)에 버전을 묻지 않고 바로 쓴다 (시작 단축, 오프라인에서도 깔끔)
            return WhisperModel(name, local_files_only=True, **kw)
        except Exception as e:  # noqa: BLE001 - 캐시에 없으면 처음 한 번 내려받기
            log.info("STT 모델 캐시 없음 → 내려받기 (%s)", type(e).__name__)
            return WhisperModel(name, **kw)

    def _warmup(self, model: Any) -> None:
        segs, _ = model.transcribe(np.zeros(STT_SAMPLE_RATE, dtype=np.float32), language=self.language,
                                   beam_size=1, vad_filter=False)
        list(segs)

    def load(self) -> str:
        """모델을 준비하고 사용 장치를 돌려준다. GPU 실패 시 CPU로 전환."""
        with self._lock:
            if self._model is not None:
                return self.device
            if self.device_pref in ("auto", "cuda"):
                missing = self._gpu_check()
                if missing:
                    self.fallback_reason = f"GPU 라이브러리 없음: {', '.join(missing)}"
                else:
                    t0 = time.perf_counter()
                    ok, res = run_with_timeout(
                        lambda: self._warm(self._create(self.model_name, "cuda", self.gpu_compute)),
                        self.warmup_timeout_s)
                    if ok:
                        self._model, self.device = res, f"cuda:{self.model_name}"
                        log.info("STT GPU 준비 (%s, %.1fs)", self.model_name, time.perf_counter() - t0)
                        return self.device
                    self.fallback_reason = f"GPU 초기화 실패: {type(res).__name__}: {res}"
                if self.device_pref == "cuda":
                    raise STTError("GPU로 음성 인식을 시작하지 못했어요.", self.fallback_reason)
                log.warning("STT CPU로 전환: %s", self.fallback_reason)
            try:
                self._model = self._warm(self._create(self.cpu_model, "cpu", self.cpu_compute))
            except Exception as e:  # noqa: BLE001
                raise STTError("음성 인식 모델을 불러오지 못했어요. 인터넷 연결(첫 다운로드)과 디스크 공간을 확인해 주세요.",
                               f"{type(e).__name__}: {e}") from e
            self.device = f"cpu:{self.cpu_model}"
            return self.device

    def _warm(self, model: Any) -> Any:
        self._warmup(model)
        return model

    def transcribe(self, clip: AudioClip) -> Transcript:
        self.load()
        audio = clip.resampled(STT_SAMPLE_RATE)
        t0 = time.perf_counter()
        try:
            segs, _ = self._model.transcribe(audio.samples, language=self.language, beam_size=self.beam_size,
                                             vad_filter=True)
            text = "".join(s.text for s in segs).strip()
        except Exception as e:  # noqa: BLE001
            raise STTError("음성을 글자로 바꾸는 중 오류가 났어요. 다시 말씀해 주세요.",
                           f"{type(e).__name__}: {e}") from e
        return Transcript(text=text, audio_s=audio.duration_s, elapsed_ms=(time.perf_counter() - t0) * 1000,
                          device=self.device)
