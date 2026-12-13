"""음성 파이프라인 상태 관리 (TRD §5.1).

IDLE ─녹음 시작─▶ RECORDING ─녹음 종료─▶ TRANSCRIBING ─▶ THINKING ─▶ SPEAKING ─▶ IDLE
오류는 ERROR 상태를 거쳐 IDLE로 돌아온다. 한 번에 하나의 파이프라인만 실행한다.
"""
from __future__ import annotations

import enum
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from llm.errors import AssistantError
from llm.ollama_client import ChatResult
from voice.audio import SILENT_PEAK, AudioClip, NoSpeechError, SilentInputError, Transcript
from voice.speaker import Speaker
from voice.tts_engine import SentenceSplitter
from voice.wake import follow_up_command, strip_wake

log = logging.getLogger(__name__)


class VoiceState(str, enum.Enum):
    IDLE = "대기"
    RECORDING = "녹음 중"
    TRANSCRIBING = "인식 중"
    THINKING = "생각 중"
    SPEAKING = "말하는 중"
    ERROR = "오류"


@dataclass
class VoiceTurn:
    """음성 한 턴의 결과와 구간별 시간(ms). 시간은 녹음 종료(=처리 시작) 기준."""

    transcript: Transcript | None = None
    reply: ChatResult | None = None
    spoke_all: bool = False
    timings: dict[str, float] = field(default_factory=dict)
    error: AssistantError | None = None


class VoiceManager:
    def __init__(self, assistant, recorder, stt, tts, player, vad, *,
                 on_state: Callable[[VoiceState], None] | None = None,
                 llm_warmup: Callable[[], object] | None = None,
                 min_audio_s: float = 0.3) -> None:
        self.assistant = assistant
        self.recorder = recorder
        self.stt = stt
        self.tts = tts
        self.player = player
        self.vad = vad
        self.on_state = on_state
        self.min_audio_s = min_audio_s
        self.llm_warmup = llm_warmup
        self.state = VoiceState.IDLE
        self._busy = threading.Lock()
        self.speaker = Speaker(tts, player, on_first_audio=lambda: self._set(VoiceState.SPEAKING))

    def _set(self, state: VoiceState) -> None:
        self.state = state
        if self.on_state:
            try:
                self.on_state(state)
            except Exception:  # noqa: BLE001 - UI 콜백 오류가 파이프라인을 멈추지 않게
                log.exception("on_state 콜백 오류")

    # ------------------------------------------------------------------ 준비

    def preload(self) -> dict[str, str]:
        """LLM·STT·TTS를 미리 준비한다 (첫 응답 지연 줄이기). 각 엔진의 상태를 돌려준다.

        - LLM: 한 토큰만 생성해 모델을 메모리에 올린다 (콜드 로드 약 4초 실측).
        - TTS: 짧은 문장을 한 번 합성해 ONNX 세션을 데운다.
        """
        info: dict[str, str] = {}
        # TTS(Supertonic)는 CPU에서 돌아 GPU 작업(STT·LLM)과 겹치지 않으므로 동시에 준비한다
        tts_thread = threading.Thread(target=self._preload_tts, args=(info,), name="preload-tts", daemon=True)
        tts_thread.start()
        # LLM은 Ollama 서버 프로세스가 올리므로 Whisper(이 프로세스) 적재와 동시에 시작한다.
        # 예전에는 Whisper 적재 직후 첫 LLM 호출이 느려져 차례로 했지만, 동시에 올린 뒤 짧게 한 번 더 데우면
        # 첫 실제 답변도 0.1초대로 같다 (실측: 차례 13.3~13.9s → 동시 6.9~7.6s, LLM이 내려가 있던 상태)
        llm_err: list[AssistantError] = []

        def warm_llm() -> None:
            try:
                self.llm_warmup()
            except AssistantError as e:
                llm_err.append(e)
            except Exception as e:  # noqa: BLE001 - 스레드에서 죽지 않게
                llm_err.append(AssistantError(f"LLM 준비 실패 ({type(e).__name__})", str(e)))

        llm_thread = None
        if self.llm_warmup is not None:
            llm_thread = threading.Thread(target=warm_llm, name="preload-llm", daemon=True)
            llm_thread.start()
        try:
            info["stt"] = self.stt.load()
        except AssistantError as e:
            info["stt"] = f"실패: {e.user_message}"
        if llm_thread is not None:
            llm_thread.join()
            if not llm_err:
                warm_llm()          # Whisper가 GPU에 올라온 뒤 한 번 더 (0.1초 정도)
            info["llm"] = f"실패: {llm_err[0].user_message}" if llm_err else "ok"
        tts_thread.join()
        return info

    def _preload_tts(self, info: dict[str, str]) -> None:
        try:
            load = getattr(self.tts, "load", None)
            if callable(load):
                load()
            self.tts.synthesize("네.")
            info["tts"] = getattr(self.tts, "name", "?")
        except AssistantError as e:
            info["tts"] = f"실패: {e.user_message}"
        except Exception as e:  # noqa: BLE001 - 스레드에서 죽지 않게
            info["tts"] = f"실패: {type(e).__name__}"

    # ------------------------------------------------------------------ 녹음

    def _mic_name(self) -> str:
        try:
            return self.recorder.check_device()
        except Exception:  # noqa: BLE001
            return ""

    def start_recording(self) -> None:
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("음성 처리 중입니다")
        try:
            self.speaker.stop()  # 말하는 중이면 끊고 듣기
            self.recorder.start()
        except BaseException:
            self._busy.release()
            raise
        self._set(VoiceState.RECORDING)

    def stop_recording(self) -> AudioClip:
        try:
            return self.recorder.stop()
        finally:
            self._set(VoiceState.IDLE)
            if self._busy.locked():
                self._busy.release()

    # ------------------------------------------------------------------ 처리

    def process(self, clip: AudioClip, *, on_token: Callable[[str], None] | None = None,
                on_transcript: Callable[[Transcript], None] | None = None,
                cancel: threading.Event | None = None, speak: bool = True) -> VoiceTurn:
        """녹음된 음성을 인식 → 응답 생성 → 말하기까지 처리한다. 오류는 VoiceTurn.error로 돌려준다."""
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("음성 처리 중입니다")
        turn = VoiceTurn()
        t0 = time.perf_counter()
        ms = lambda: (time.perf_counter() - t0) * 1000  # noqa: E731
        try:
            self._set(VoiceState.TRANSCRIBING)
            rms, peak = clip.level()
            if clip.duration_s >= self.min_audio_s and peak < SILENT_PEAK:
                raise SilentInputError(self._mic_name(), f"{clip.duration_s:.2f}s, 무음 입력 rms={rms:.6f} peak={peak:.6f}")
            if clip.duration_s < self.min_audio_s or not self.vad.has_speech(clip):
                raise NoSpeechError(f"{clip.duration_s:.2f}s, 음성 구간 없음 rms={rms:.4f} peak={peak:.4f}")
            turn.timings["vad_ms"] = ms()
            turn.transcript = self.stt.transcribe(clip)
            turn.timings["stt_ms"] = ms()
            if not turn.transcript.text:
                raise NoSpeechError("인식 결과가 비어 있음")
            if on_transcript:
                on_transcript(turn.transcript)
            if cancel is not None and cancel.is_set():
                return turn
            turn.reply, turn.spoke_all, turn.error = self._reply(turn.transcript.text, "voice", on_token,
                                                                 cancel, speak, turn.timings, t0)
            turn.timings["total_ms"] = ms()
            return turn
        except AssistantError as e:
            self._set(VoiceState.ERROR)
            turn.error = e
            log.warning("음성 턴 오류: %s", e)
            return turn
        finally:
            self._set(VoiceState.IDLE)
            self._busy.release()

    def speak_reply(self, text: str, *, on_token: Callable[[str], None] | None = None,
                    cancel: threading.Event | None = None, mode: str = "text") -> VoiceTurn:
        """텍스트(또는 호출어 뒤 명령)에 대한 응답을 생성하면서 말한다 (/tts on·호출어 모드)."""
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("음성 처리 중입니다")
        turn = VoiceTurn()
        t0 = time.perf_counter()
        try:
            turn.reply, turn.spoke_all, turn.error = self._reply(text, mode, on_token, cancel, True,
                                                                 turn.timings, t0)
            return turn
        except AssistantError as e:
            turn.error = e
            return turn
        finally:
            self._set(VoiceState.IDLE)
            self._busy.release()

    def _reply(self, text, mode, on_token, cancel, speak, timings,
               t0) -> tuple[ChatResult, bool, AssistantError | None]:
        """응답 생성 + 문장 단위 말하기. 말하기 오류는 응답을 버리지 않고 세 번째 값으로 돌려준다."""
        self._set(VoiceState.THINKING)
        splitter = SentenceSplitter()
        if speak:
            self.speaker.begin()
        first = {"token": True}

        def token(t: str) -> None:
            if first["token"]:
                first["token"] = False
                timings["llm_first_token_ms"] = (time.perf_counter() - t0) * 1000
            if on_token:
                on_token(t)
            if speak:
                for s in splitter.feed(t):
                    self.speaker.say(s)

        try:
            result = self.assistant.send_text(text, on_token=token, cancel=cancel, input_mode=mode)
        except BaseException:
            if speak:
                self.speaker.stop()
            raise
        timings["llm_done_ms"] = (time.perf_counter() - t0) * 1000
        if not speak or result.cancelled:
            if speak:
                self.speaker.stop()
            return result, False, None
        for s in splitter.flush():
            self.speaker.say(s)
        # 첫 소리 시점은 Speaker가 기록 (말하기 스레드)
        spoke_all = self.speaker.finish()
        if self.speaker.first_audio_at is not None:
            timings["first_audio_ms"] = (self.speaker.first_audio_at - t0) * 1000
        return result, spoke_all, self.speaker.error

    def stop_speaking(self) -> None:
        self.speaker.stop()

    # ------------------------------------------------------------------ 호출어 모드

    def hear(self, clip: AudioClip, follow_up: bool = False, barge_in: bool = False) -> WakeHit | None:
        """계속 듣기에서 잘라 온 말 → 호출어로 시작하면 WakeHit, 아니면 None.

        follow_up: 고라가 방금 대답한 직후라 호출어 없이도 받는 구간. 처리 중이면(다른 턴) 무시한다.
        barge_in: 고라가 대답하는 중에 끼어들기. 처리 중이어도 듣되, 호출어로 시작하는 말만 받는다
                  (고라 자신의 목소리·주변 소리에 반응하지 않도록 이어 말하기는 적용하지 않음).
        호출어가 아닌 말은 내용을 로그에 남기지 않는다.
        """
        if (self._busy.locked() and not barge_in) or clip.duration_s < self.min_audio_s:
            return None
        try:
            tr = self.stt.transcribe(clip)
        except AssistantError as e:
            log.warning("호출어 인식 실패: %s", type(e).__name__)
            return None
        cmd = follow_up_command(tr.text) if (follow_up and not barge_in) else strip_wake(tr.text)
        if cmd is None:
            log.debug("호출어 아님 (%.1fs)", clip.duration_s)
            return None
        return WakeHit(cmd, tr)

    def acknowledge(self, text: str = "네?") -> None:
        """'고라야'만 불렸을 때 짧게 대답한다."""
        if not self._busy.acquire(blocking=False):
            return
        try:
            self.speaker.begin()
            self.speaker.say(text)
            self.speaker.finish()
        finally:
            self._set(VoiceState.IDLE)
            self._busy.release()


@dataclass
class WakeHit:
    command: str              # 호출어를 뗀 명령 ("" = 호출어만)
    transcript: Transcript
