"""문장 큐 → 합성 → 재생 (TRD §5.3). 첫 문장이 준비되는 대로 말하기 시작한다."""
from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Callable

from llm.errors import AssistantError
from voice.audio import AudioClip

log = logging.getLogger(__name__)

_DONE = object()


class Speaker:
    """say()로 넣은 문장을 순서대로 합성·재생한다. 한 응답(turn)마다 begin() → say()* → finish()."""

    def __init__(self, tts, player, *, on_first_audio: Callable[[], None] | None = None,
                 on_error: Callable[[AssistantError], None] | None = None) -> None:
        self.tts = tts
        self.player = player
        self.on_first_audio = on_first_audio
        self.on_error = on_error
        self._q: queue.Queue = queue.Queue()
        self._stopped = threading.Event()
        self._worker: threading.Thread | None = None
        self.first_audio_at: float | None = None
        self.spoken: list[str] = []
        self.error: AssistantError | None = None

    def begin(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self.stop()
            self._worker.join(5)
        self._q = queue.Queue()
        self._stopped.clear()
        self.first_audio_at, self.spoken, self.error = None, [], None
        self._worker = threading.Thread(target=self._run, name="speaker", daemon=True)
        self._worker.start()

    def say(self, sentence: str) -> None:
        if not self._stopped.is_set():
            self._q.put(sentence)

    def finish(self, timeout_s: float | None = None) -> bool:
        """모든 문장을 다 말할 때까지 기다린다. 끝까지 말했으면 True (중단·오류면 False)."""
        self._q.put(_DONE)
        if self._worker is not None:
            self._worker.join(timeout_s)
        return not self._stopped.is_set() and self.error is None

    def stop(self) -> None:
        """말하기를 즉시 멈추고 남은 문장을 버린다 (FR-15)."""
        self._stopped.set()
        self.player.stop()
        self._q.put(_DONE)

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is _DONE or self._stopped.is_set():
                return
            try:
                clip: AudioClip = self.tts.synthesize(item)
                if self._stopped.is_set():
                    return
                if self.first_audio_at is None:
                    self.first_audio_at = time.perf_counter()
                    if self.on_first_audio:
                        self.on_first_audio()
                self.spoken.append(item)
                if not self.player.play(clip):
                    return
            except AssistantError as e:
                log.warning("말하기 실패: %s", e)
                self.error = e
                if self.on_error:
                    self.on_error(e)
                return
