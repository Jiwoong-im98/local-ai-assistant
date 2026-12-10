"""음성 계층 공통 타입과 예외 (TRD §5.2)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from llm.errors import AssistantError

STT_SAMPLE_RATE = 16_000


@dataclass
class AudioClip:
    """모노 float32 오디오 (-1.0 ~ 1.0)."""

    samples: np.ndarray
    sample_rate: int

    def __post_init__(self) -> None:
        s = np.asarray(self.samples, dtype=np.float32)
        if s.ndim == 2:
            # (1, N): Supertonic 출력 / (N, C): 스테레오 파일 → 채널 평균
            s = s[0] if s.shape[0] == 1 else s.mean(axis=1)
        self.samples = s

    @property
    def duration_s(self) -> float:
        return len(self.samples) / self.sample_rate if self.sample_rate else 0.0

    def resampled(self, rate: int) -> "AudioClip":
        """선형 보간 리샘플링 (STT 입력 16kHz 맞추기용, 음성 인식에는 충분한 품질)."""
        if rate == self.sample_rate:
            return self
        if len(self.samples) == 0:
            return AudioClip(self.samples, rate)
        n = int(round(len(self.samples) * rate / self.sample_rate))
        x_old = np.linspace(0.0, 1.0, num=len(self.samples), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=n, endpoint=False)
        return AudioClip(np.interp(x_new, x_old, self.samples).astype(np.float32), rate)

    @classmethod
    def from_file(cls, path: str) -> "AudioClip":
        import soundfile as sf
        data, sr = sf.read(path, dtype="float32", always_2d=False)
        return cls(data, sr)

    def save(self, path: str) -> None:
        import soundfile as sf
        sf.write(path, self.samples, self.sample_rate)


@dataclass
class Transcript:
    text: str
    audio_s: float
    elapsed_ms: float
    device: str


# --------------------------------------------------------------------------- 예외

class VoiceError(AssistantError):
    pass


class MicrophoneError(VoiceError):
    pass


class AudioOutputError(VoiceError):
    pass


class NoSpeechError(VoiceError):
    def __init__(self, detail: str = "") -> None:
        super().__init__("말씀이 들리지 않았어요. 마이크 가까이에서 다시 말씀해 주세요.", detail)


class STTError(VoiceError):
    pass


class TTSError(VoiceError):
    pass
