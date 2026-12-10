"""마이크 녹음과 스피커 재생 (sounddevice). TRD §5.2 Recorder / Player."""
from __future__ import annotations

import logging
import threading
import time

import numpy as np

from voice.audio import STT_SAMPLE_RATE, AudioClip, AudioOutputError, MicrophoneError

log = logging.getLogger(__name__)


def _sd():
    import sounddevice as sd
    return sd


def _mic_error(e: Exception) -> MicrophoneError:
    text = str(e).lower()
    if "invalid device" in text or "no default" in text or "device unavailable" in text:
        msg = "사용할 수 있는 마이크가 없어요. 마이크 연결과 Windows 소리 설정의 기본 입력 장치를 확인해 주세요."
    elif "unanticipated host error" in text or "access" in text or "denied" in text:
        msg = ("마이크를 열 수 없어요. 다른 프로그램이 사용 중이거나 Windows 개인정보 설정에서 "
               "마이크 접근이 꺼져 있을 수 있어요.")
    else:
        msg = "마이크를 여는 중 오류가 났어요. 마이크 연결을 확인하고 다시 시도해 주세요."
    return MicrophoneError(msg, f"{type(e).__name__}: {e}")


class Recorder:
    """start() ~ stop() 사이의 마이크 입력을 16kHz 모노로 모은다."""

    def __init__(self, sample_rate: int = STT_SAMPLE_RATE, device: int | str | None = None,
                 max_seconds: float = 30.0) -> None:
        self.sample_rate = sample_rate
        self.device = device
        self.max_seconds = max_seconds
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._lock = threading.Lock()
        self._frames = 0
        self.truncated = False

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def check_device(self) -> str:
        """기본(또는 지정) 입력 장치 이름. 없으면 MicrophoneError."""
        try:
            info = _sd().query_devices(self.device, kind="input")
        except Exception as e:  # noqa: BLE001
            raise _mic_error(e) from e
        return str(info["name"])

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ARG002
        if status:
            log.debug("마이크 상태: %s", status)
        with self._lock:
            if self._frames >= self.max_seconds * self.sample_rate:
                self.truncated = True
                return
            self._chunks.append(indata[:, 0].copy())
            self._frames += frames

    def start(self) -> None:
        if self._stream is not None:
            return
        sd = _sd()
        self._chunks, self._frames, self.truncated = [], 0, False
        try:
            self._stream = sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32",
                                          device=self.device, callback=self._callback)
            self._stream.start()
        except Exception as e:  # noqa: BLE001
            self._stream = None
            raise _mic_error(e) from e

    def stop(self) -> AudioClip:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # noqa: BLE001
                log.warning("마이크 스트림 종료 오류: %s", e)
        with self._lock:
            data = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
        return AudioClip(data, self.sample_rate)


class Player:
    """오디오 재생. play()는 끝나거나 stop()될 때까지 막힌다."""

    def __init__(self, device: int | str | None = None) -> None:
        self.device = device
        self._stop = threading.Event()

    def play(self, clip: AudioClip) -> bool:
        """재생한다. 끝까지 재생하면 True, 중간에 멈추면 False."""
        if len(clip.samples) == 0:
            return True
        sd = _sd()
        self._stop.clear()
        try:
            sd.play(clip.samples, clip.sample_rate, device=self.device)
        except Exception as e:  # noqa: BLE001
            raise AudioOutputError("스피커로 소리를 낼 수 없어요. 출력 장치를 확인해 주세요.",
                                   f"{type(e).__name__}: {e}") from e
        deadline = time.monotonic() + clip.duration_s + 2.0
        while time.monotonic() < deadline:
            if self._stop.wait(0.02):
                sd.stop()
                return False
            stream = sd.get_stream()
            if not stream.active:
                return True
        sd.stop()
        return True

    def stop(self) -> None:
        self._stop.set()
