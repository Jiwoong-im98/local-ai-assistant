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


def resolve_device(device: int | str | None) -> int | str | None:
    """장치 이름을 기본 호스트 API(MME)의 번호로 바꾼다. 같은 이름이 드라이버별로 여러 개라 이름만으로는 모호하다."""
    if not isinstance(device, str) or not device.strip():
        return device if isinstance(device, int) else None
    if device.isdigit():
        return int(device)
    try:
        sd = _sd()
        api = getattr(sd.default, "hostapi", 0)
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and d["hostapi"] == api and d["name"] == device:
                return i
    except Exception:  # noqa: BLE001
        pass
    return device


class Recorder:
    """start() ~ stop() 사이의 마이크 입력을 16kHz 모노로 모은다."""

    def __init__(self, sample_rate: int = STT_SAMPLE_RATE, device: int | str | None = None,
                 max_seconds: float = 30.0) -> None:
        self.sample_rate = sample_rate
        self.device = resolve_device(device)
        self.max_seconds = max_seconds
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._lock = threading.Lock()
        self._frames = 0
        self.truncated = False
        self.level = 0.0            # 녹음 중 최근 입력 크기 (RMS, 화면 막대용)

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
            chunk = indata[:, 0].copy()
            self._chunks.append(chunk)
            self._frames += frames
            self.level = float(np.sqrt(np.mean(chunk * chunk))) if len(chunk) else 0.0

    def start(self) -> None:
        if self._stream is not None:
            return
        sd = _sd()
        self._chunks, self._frames, self.truncated, self.level = [], 0, False, 0.0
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


    def set_device(self, device: int | str | None) -> None:
        """입력 장치를 바꾼다 (녹음 중이 아닐 때). None이면 Windows 기본 장치."""
        if self._stream is not None:
            raise RuntimeError("녹음 중에는 마이크를 바꿀 수 없어요")
        self.device = resolve_device(device)

    def measure(self, seconds: float = 1.5) -> tuple[float, float]:
        """잠깐 녹음해서 (RMS, 최대값)을 잰다. 마이크 테스트용, 녹음 내용은 버린다."""
        self.start()
        time.sleep(seconds)
        return self.stop().level()


def list_input_devices() -> list[str]:
    """기본 호스트 API(MME)의 입력 장치 이름 (중복 제거). 실패하면 빈 목록."""
    try:
        sd = _sd()
        api = getattr(sd.default, "hostapi", 0)
        names = []
        for d in sd.query_devices():
            if d["max_input_channels"] > 0 and d["hostapi"] == api and "사운드 매퍼" not in d["name"] \
                    and "Sound Mapper" not in d["name"] and d["name"] not in names:
                names.append(d["name"])
        return names
    except Exception as e:  # noqa: BLE001
        log.warning("입력 장치 목록 실패: %s", type(e).__name__)
        return []


class Player:
    """오디오 재생. play()는 끝나거나 stop()될 때까지 막힌다."""

    def __init__(self, device: int | str | None = None) -> None:
        self.device = device
        self._stop = threading.Event()
        self._now: tuple[np.ndarray, int, float] | None = None   # 재생 중인 (소리, 샘플레이트, 시작 시각)

    def level(self) -> float:
        """지금 재생 중인 부분의 소리 크기 (RMS, 화면 파형용). 재생 중이 아니면 0."""
        now = self._now
        if now is None:
            return 0.0
        samples, rate, t0 = now
        pos = int((time.monotonic() - t0) * rate)
        win = samples[max(0, pos - 512): pos + 512]
        return float(np.sqrt(np.mean(win * win))) if len(win) else 0.0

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
        self._now = (clip.samples, clip.sample_rate, time.monotonic())
        try:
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
        finally:
            self._now = None

    def stop(self) -> None:
        self._stop.set()
