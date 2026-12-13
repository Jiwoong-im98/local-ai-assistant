"""호출어 대기 모드: F9 없이 "고라야"로 부르기.

- WakeListener: 마이크를 계속 열어 두고, Silero VAD로 말소리 구간만 잘라 on_utterance(AudioClip)로 넘긴다.
  paused()가 참이면(고라가 처리·말하는 중, F9 녹음 중 등) 들어온 소리를 버린다 → 자기 목소리에 반응하지 않음.
- strip_wake: 인식 결과가 호출어로 시작하면 나머지 명령을 돌려준다. 아니면 None (무시).
- 녹음은 저장하지 않고, 호출어가 아닌 말의 내용은 로그에 남기지 않는다. 모든 처리는 이 PC 안에서만.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from voice.audio import SILENT_PEAK, STT_SAMPLE_RATE, AudioClip

log = logging.getLogger(__name__)

FRAME = 512                       # Silero VAD 프레임 (16kHz에서 32ms)
FRAME_S = FRAME / STT_SAMPLE_RATE

# 실측(2026-12-13, Supertonic F1·M1 → Whisper): "고라야" 6/6 정확, "고라,"는 "고라"·"고라즉"으로 적힘.
# "골라 줘"처럼 흔한 말에는 반응하지 않도록 '골라'·'구라'는 '야'가 붙을 때만 받는다
# (실사용 기록에서 '고라야'가 '구라야'로 적힌 사례 있음).
_WAKE = re.compile(r"^[\s\W]*(?:(?:음|어|아|저기|헤이|hey)[\s,.!~]+)?(?:고라(?:야|아)?|코라야|골라야|구라야)"
                   r"(?=[\s,.!?~]|$)[\s,.!?~]*", re.I)
# Whisper가 잡음·무음에서 자주 지어내는 문장 (후속 대화 모드에서 명령으로 받지 않음)
_HALLUCINATION = re.compile(r"시청해\s*주셔서|구독|좋아요|MBC\s*뉴스|자막|다음 영상|감사합니다\.?$")


def strip_wake(text: str) -> str | None:
    """'고라야 볼륨 20으로' → '볼륨 20으로', '고라야' → '', 호출어가 없으면 None."""
    m = _WAKE.match(text or "")
    if not m:
        return None
    return text[m.end():].strip()


STOP = re.compile(r"^(?:그만|멈춰|멈춰\s*줘|조용|조용히\s*해|됐어|됐다|스톱|stop|중지|그만해|그만해\s*줘|쉿)[\s.!~]*$", re.I)


def is_stop(command: str) -> bool:
    """'고라야 그만' 같은 끊기 명령 (새 대답을 만들지 않고 말하기만 멈춘다)."""
    return bool(STOP.match((command or "").strip()))


def follow_up_command(text: str) -> str | None:
    """후속 대화(대답 직후 몇 초): 호출어 없이도 받되, 너무 짧거나 Whisper가 지어낸 문장은 버린다."""
    rest = strip_wake(text)
    if rest is not None:
        return rest
    t = (text or "").strip()
    if len(t.strip(" .,!?~")) < 2 or _HALLUCINATION.search(t):
        return None
    return t


class Segmenter:
    """프레임별 말소리 확률로 발화 구간을 자른다 (순수 로직, 테스트 가능).

    prob_fn(frames: ndarray[n*512]) → 프레임별 확률 n개.
    """

    def __init__(self, prob_fn: Callable[[np.ndarray], np.ndarray], *, start_th: float = 0.5,
                 keep_th: float = 0.35, min_speech_s: float = 0.25, end_silence_s: float = 0.7,
                 preroll_s: float = 0.3, max_s: float = 12.0) -> None:
        self.prob_fn = prob_fn
        self.start_th, self.keep_th = start_th, keep_th
        self.min_speech = int(min_speech_s / FRAME_S)
        self.end_silence = int(end_silence_s / FRAME_S)
        self.max_frames = int(max_s / FRAME_S)
        self._pre: deque[np.ndarray] = deque(maxlen=max(1, int(preroll_s / FRAME_S)))
        self._rest = np.zeros(0, dtype=np.float32)
        self.reset()

    def reset(self) -> None:
        self._buf: list[np.ndarray] = []
        self._speech = 0
        self._silence = 0
        self._pre.clear()
        self._rest = np.zeros(0, dtype=np.float32)

    @property
    def in_speech(self) -> bool:
        return bool(self._buf)

    def feed(self, samples: np.ndarray) -> list[np.ndarray]:
        x = np.concatenate([self._rest, np.asarray(samples, dtype=np.float32)])
        n = len(x) // FRAME
        self._rest = x[n * FRAME:]
        if n == 0:
            return []
        frames = x[: n * FRAME].reshape(n, FRAME)
        probs = np.asarray(self.prob_fn(frames.reshape(-1)), dtype=np.float32).reshape(-1)
        out: list[np.ndarray] = []
        for f, p in zip(frames, probs):
            if not self._buf:
                if p >= self.start_th:
                    self._buf = [*self._pre, f]
                    self._speech, self._silence = 1, 0
                else:
                    self._pre.append(f)
                continue
            self._buf.append(f)
            if p >= self.keep_th:
                self._speech += 1
                self._silence = 0
            else:
                self._silence += 1
            if self._silence >= self.end_silence or len(self._buf) >= self.max_frames:
                if self._speech >= self.min_speech:
                    keep = len(self._buf) - max(0, self._silence - int(0.2 / FRAME_S))  # 끝 무음은 0.2초만
                    out.append(np.concatenate(self._buf[:keep]))
                self._buf, self._speech, self._silence = [], 0, 0
                self._pre.clear()
        return out


def silero_probs() -> Callable[[np.ndarray], np.ndarray]:
    """faster-whisper에 들어 있는 Silero VAD(ONNX, CPU 1스레드)로 프레임별 말소리 확률."""
    from faster_whisper.vad import get_vad_model

    model = get_vad_model()

    def probs(audio: np.ndarray) -> np.ndarray:
        return np.asarray(model(audio)).reshape(-1)

    return probs


class WakeListener:
    """마이크를 계속 듣다가 발화 구간을 on_utterance로 넘긴다 (워커 스레드에서 호출)."""

    SILENT_CHECK_S = 4.0

    def __init__(self, on_utterance: Callable[[AudioClip], None], *, device=None,
                 paused: Callable[[], bool] = lambda: False, on_silent: Callable[[], None] | None = None,
                 prob_fn: Callable[[np.ndarray], np.ndarray] | None = None, stream_factory=None) -> None:
        self.on_utterance = on_utterance
        self.device = device
        self.paused = paused
        self.on_silent = on_silent
        self._prob_fn = prob_fn
        self._stream_factory = stream_factory
        self._q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=400)
        self._stream = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.level = 0.0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ARG002
        try:
            self._q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass   # 처리(STT)가 밀리면 오래된 소리는 버린다

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        seg = Segmenter(self._prob_fn or silero_probs())
        if self._stream_factory is not None:
            self._stream = self._stream_factory(self._callback)
        else:
            import sounddevice as sd

            from voice.microphone import _mic_error
            try:
                self._stream = sd.InputStream(samplerate=STT_SAMPLE_RATE, channels=1, dtype="float32",
                                              blocksize=FRAME * 4, device=self.device, callback=self._callback)
            except Exception as e:  # noqa: BLE001
                raise _mic_error(e) from e
        self._stream.start()
        self._thread = threading.Thread(target=self._run, args=(seg,), name="wake-listener", daemon=True)
        self._thread.start()
        log.info("호출어 대기 시작")

    def stop(self) -> None:
        self._stop.set()
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # noqa: BLE001
                log.warning("호출어 마이크 종료 오류: %s", e)
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout=3)
        log.info("호출어 대기 끝")

    def _run(self, seg: Segmenter) -> None:
        started = time.monotonic()
        peak, warned = 0.0, False
        was_paused = False
        while not self._stop.is_set():
            try:
                x = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if x is None:
                break
            if len(x):
                self.level = float(np.sqrt(np.mean(x * x)))
                peak = max(peak, float(np.abs(x).max()))
            if not warned and time.monotonic() - started > self.SILENT_CHECK_S:
                warned = True
                if peak < SILENT_PEAK and self.on_silent is not None:
                    self.on_silent()
            if self.paused():
                if not was_paused:
                    seg.reset()
                was_paused = True
                continue
            if was_paused:
                seg.reset()        # 쉬는 동안 쌓인 앞부분(고라 목소리 끝 등)은 버린다
                was_paused = False
            for utt in seg.feed(x):
                try:
                    self.on_utterance(AudioClip(utt, STT_SAMPLE_RATE))
                except Exception:  # noqa: BLE001 - 듣기는 계속
                    log.exception("호출어 처리 오류")
