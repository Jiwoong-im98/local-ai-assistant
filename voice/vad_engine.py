"""음성 구간 감지 — faster-whisper 내장 Silero VAD(ONNX) 사용 (engine-selection.md)."""
from __future__ import annotations

from dataclasses import dataclass

from voice.audio import STT_SAMPLE_RATE, AudioClip


@dataclass
class Segment:
    start_s: float
    end_s: float


class SileroVAD:
    def __init__(self, threshold: float = 0.5, min_speech_ms: int = 200,
                 min_silence_ms: int = 500) -> None:
        self.threshold = threshold
        self.min_speech_ms = min_speech_ms
        self.min_silence_ms = min_silence_ms

    def speech_segments(self, clip: AudioClip) -> list[Segment]:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        audio = clip.resampled(STT_SAMPLE_RATE)
        if len(audio.samples) < STT_SAMPLE_RATE // 10:  # 0.1초 미만
            return []
        opts = VadOptions(threshold=self.threshold, min_speech_duration_ms=self.min_speech_ms,
                          min_silence_duration_ms=self.min_silence_ms)
        stamps = get_speech_timestamps(audio.samples, opts, sampling_rate=STT_SAMPLE_RATE)
        return [Segment(s["start"] / STT_SAMPLE_RATE, s["end"] / STT_SAMPLE_RATE) for s in stamps]

    def has_speech(self, clip: AudioClip) -> bool:
        return bool(self.speech_segments(clip))
