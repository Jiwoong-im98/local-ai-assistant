"""voice/: 문장 분리, 말하기 큐, 파이프라인 상태, STT 장치 전환 (가짜 엔진) + 실제 엔진 통합 테스트."""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from llm.errors import LLMUnavailableError
from llm.ollama_client import ChatResult, ChatStats
from voice.audio import AudioClip, MicrophoneError, NoSpeechError, STTError, Transcript, TTSError
from voice.speaker import Speaker
from voice.stt_engine import WhisperSTT, run_with_timeout
from voice.tts_engine import FallbackTTS, SentenceSplitter, clean_for_tts
from voice.voice_manager import VoiceManager, VoiceState

SR = 16_000


def tone(seconds=1.0, sr=SR):
    t = np.arange(int(seconds * sr)) / sr
    return AudioClip(0.3 * np.sin(2 * np.pi * 220 * t), sr)


# ------------------------------------------------------------------ 가짜 엔진

class FakeTTS:
    name = "fake"

    def __init__(self, fail_on=None):
        self.fail_on = fail_on
        self.texts = []

    def synthesize(self, text):
        if self.fail_on and self.fail_on in text:
            raise TTSError("합성 실패")
        self.texts.append(text)
        return AudioClip(np.zeros(160, dtype=np.float32), SR)


class FakePlayer:
    def __init__(self, delay=0.0):
        self.played = []
        self.delay = delay
        self._stop = threading.Event()

    def play(self, clip):
        self._stop.clear()
        if self._stop.wait(self.delay):
            return False
        self.played.append(clip)
        return True

    def stop(self):
        self._stop.set()


class FakeVAD:
    def __init__(self, speech=True):
        self.speech = speech

    def has_speech(self, clip):
        return self.speech


class FakeSTT:
    device = "fake"
    fallback_reason = ""

    def __init__(self, text="메모장 열어 줘", error=None):
        self.text, self.error = text, error

    def load(self):
        return "fake"

    def transcribe(self, clip):
        if self.error:
            raise self.error
        return Transcript(self.text, clip.duration_s, 5.0, "fake")


class FakeAssistant:
    def __init__(self, tokens=("네, ", "메모장을 ", "열게요. ", "잠시만요!"), error=None, cancelled=False):
        self.tokens, self.error, self.cancelled = tokens, error, cancelled
        self.calls = []

    def send_text(self, text, *, on_token=None, on_thinking=None, cancel=None, input_mode="text"):
        self.calls.append((text, input_mode))
        if self.error:
            raise self.error
        for t in self.tokens:
            on_token and on_token(t)
        return ChatResult("".join(self.tokens), ChatStats(output_tokens=4), cancelled=self.cancelled)


class FakeRecorder:
    def __init__(self, error=None):
        self.error = error
        self.started = False

    def start(self):
        if self.error:
            raise self.error
        self.started = True

    def stop(self):
        self.started = False
        return tone(1.0)


def manager(**kw):
    states = []
    parts = dict(assistant=FakeAssistant(), recorder=FakeRecorder(), stt=FakeSTT(), tts=FakeTTS(),
                 player=FakePlayer(), vad=FakeVAD())
    parts.update(kw)
    vm = VoiceManager(parts["assistant"], parts["recorder"], parts["stt"], parts["tts"], parts["player"],
                      parts["vad"], on_state=states.append)
    return vm, states, parts


# ------------------------------------------------------------------ 텍스트 처리

def test_clean_for_tts_removes_markdown_emoji_url():
    assert clean_for_tts("**굵게** 😊 https://a.com 참고\n- 항목") == "굵게 링크 참고 항목"


def test_sentence_splitter_streams_and_protects_numbers():
    sp = SentenceSplitter(first_soft_limit=0)
    out = []
    for tok in ["안녕", "하세요. 오늘", "은 3", ".5도", "예요! 좋", "은 하루"]:
        out += sp.feed(tok)
    out += sp.flush()
    assert out == ["안녕하세요.", "오늘은 3.5도예요!", "좋은 하루"]


def test_sentence_splitter_soft_splits_long_first_sentence_only():
    sp = SentenceSplitter(first_soft_limit=20)
    out = sp.feed("리스트는 수정이 가능한 데이터 타입이고, 튜플은 수정이 불가능합니다. 둘 다 순서가 있고, 인덱스로 접근합니다. ")
    assert out == ["리스트는 수정이 가능한 데이터 타입이고,", "튜플은 수정이 불가능합니다.",
                   "둘 다 순서가 있고, 인덱스로 접근합니다."]


def test_sentence_splitter_newline_and_short():
    sp = SentenceSplitter()
    assert sp.feed("1.\n첫째 줄\n") == ["첫째 줄"]  # "1." 은 너무 짧아 버림


# ------------------------------------------------------------------ Speaker

def test_speaker_plays_in_order():
    tts, player = FakeTTS(), FakePlayer()
    sp = Speaker(tts, player)
    sp.begin()
    for s in ["하나.", "둘.", "셋."]:
        sp.say(s)
    assert sp.finish(2) is True
    assert tts.texts == ["하나.", "둘.", "셋."] and len(player.played) == 3
    assert sp.first_audio_at is not None


def test_speaker_stop_discards_rest():
    tts, player = FakeTTS(), FakePlayer(delay=1.0)
    sp = Speaker(tts, player)
    sp.begin()
    for s in ["하나.", "둘.", "셋."]:
        sp.say(s)
    time.sleep(0.1)
    t0 = time.perf_counter()
    sp.stop()
    assert sp.finish(2) is False
    assert time.perf_counter() - t0 < 0.5  # FR-15: 0.5초 이내 중단
    assert len(player.played) == 0 and tts.texts == ["하나."]


def test_speaker_reports_tts_error():
    sp = Speaker(FakeTTS(fail_on="둘"), FakePlayer())
    sp.begin()
    sp.say("하나.")
    sp.say("둘.")
    assert sp.finish(2) is False
    assert isinstance(sp.error, TTSError) and sp.spoken == ["하나."]


# ------------------------------------------------------------------ VoiceManager

def test_voice_turn_happy_path_states_and_timings():
    vm, states, p = manager()
    tokens = []
    turn = vm.process(tone(), on_token=tokens.append)
    assert turn.error is None and turn.spoke_all
    assert turn.transcript.text == "메모장 열어 줘"
    assert p["assistant"].calls == [("메모장 열어 줘", "voice")]
    assert p["tts"].texts == ["네, 메모장을 열게요.", "잠시만요!"]  # 20자 이하라 쉼표에서 안 끊음
    assert states[:3] == [VoiceState.TRANSCRIBING, VoiceState.THINKING, VoiceState.SPEAKING]
    assert states[-1] == VoiceState.IDLE
    assert {"stt_ms", "llm_first_token_ms", "first_audio_ms", "total_ms"} <= set(turn.timings)


def test_no_speech_skips_stt_and_llm():
    vm, states, p = manager(vad=FakeVAD(speech=False))
    turn = vm.process(tone())
    assert isinstance(turn.error, NoSpeechError)
    assert p["assistant"].calls == [] and VoiceState.ERROR in states and states[-1] == VoiceState.IDLE


def test_silent_microphone_is_reported_as_device_problem():
    """마이크가 사실상 0만 보내면 '가까이서 말하라'가 아니라 장치 문제로 알린다 (G321 음소거 실측 peak 3e-5)."""
    from voice.audio import SilentInputError
    vm, _, p = manager()
    silent = AudioClip(np.full(SR, 1.5e-5, dtype=np.float32), SR)
    turn = vm.process(silent)
    assert isinstance(turn.error, SilentInputError) and "음소거" in turn.error.user_message
    assert p["assistant"].calls == []
    quiet_room = AudioClip((np.random.default_rng(0).standard_normal(SR) * 0.003).astype(np.float32), SR)
    vm2, _, _ = manager(vad=FakeVAD(speech=False))
    err = vm2.process(quiet_room).error
    assert isinstance(err, NoSpeechError) and not isinstance(err, SilentInputError)   # 조용한 방은 그대로


def test_clip_level_and_recorder_meter():
    assert AudioClip(np.zeros(0, dtype=np.float32), SR).level() == (0.0, 0.0)
    rms, peak = tone().level()
    assert 0.2 < rms < 0.22 and abs(peak - 0.3) < 1e-3
    from voice.microphone import Recorder
    r = Recorder()
    r._callback(np.full((160, 1), 0.5, dtype=np.float32), 160, None, None)
    assert abs(r.level - 0.5) < 1e-6


def test_resolve_device_prefers_default_host_api(monkeypatch):
    import voice.microphone as mic

    class FakeSD:
        class default:
            hostapi = 0

        @staticmethod
        def query_devices():
            return [{"name": "출력", "max_input_channels": 0, "hostapi": 0},
                    {"name": "마이크 A", "max_input_channels": 2, "hostapi": 1},
                    {"name": "마이크 A", "max_input_channels": 2, "hostapi": 0},
                    {"name": "Microsoft 사운드 매퍼 - Input", "max_input_channels": 2, "hostapi": 0}]
    monkeypatch.setattr(mic, "_sd", lambda: FakeSD)
    assert mic.resolve_device("마이크 A") == 2
    assert mic.resolve_device("7") == 7 and mic.resolve_device("") is None and mic.resolve_device(None) is None
    assert mic.resolve_device("없는 장치") == "없는 장치"
    assert mic.list_input_devices() == ["마이크 A"]


def test_empty_transcript_is_no_speech():
    vm, _, p = manager(stt=FakeSTT(text=""))
    assert isinstance(vm.process(tone()).error, NoSpeechError)
    assert p["assistant"].calls == []


def test_llm_error_is_reported_not_raised():
    vm, _, _ = manager(assistant=FakeAssistant(error=LLMUnavailableError("http://x")))
    turn = vm.process(tone())
    assert isinstance(turn.error, LLMUnavailableError) and vm.state == VoiceState.IDLE


def test_tts_error_keeps_text_reply():
    vm, _, _ = manager(tts=FakeTTS(fail_on="메모장"))
    turn = vm.process(tone())
    assert turn.reply is not None and turn.reply.text.startswith("네")
    assert isinstance(turn.error, TTSError)


def test_cancelled_reply_does_not_speak():
    vm, _, p = manager(assistant=FakeAssistant(cancelled=True))
    turn = vm.process(tone())
    assert turn.reply.cancelled and not turn.spoke_all


def test_busy_rejects_second_request():
    gate = threading.Event()

    class SlowSTT(FakeSTT):
        def transcribe(self, clip):
            gate.wait(2)
            return super().transcribe(clip)

    vm, _, _ = manager(stt=SlowSTT())
    t = threading.Thread(target=vm.process, args=(tone(),))
    t.start()
    time.sleep(0.05)
    with pytest.raises(RuntimeError):
        vm.process(tone())
    gate.set()
    t.join()


def test_microphone_error_releases_lock():
    vm, _, _ = manager(recorder=FakeRecorder(error=MicrophoneError("마이크 없음")))
    with pytest.raises(MicrophoneError):
        vm.start_recording()
    vm.process(tone())  # 잠금이 풀려 있어야 한다


def test_recording_cycle():
    vm, states, p = manager()
    vm.start_recording()
    assert p["recorder"].started and states[-1] == VoiceState.RECORDING
    clip = vm.stop_recording()
    assert clip.duration_s == pytest.approx(1.0) and states[-1] == VoiceState.IDLE


# ------------------------------------------------------------------ STT 장치 선택

class FakeWhisper:
    def __init__(self, name, device, compute_type, hang=False):
        self.name, self.device, self.hang = name, device, hang

    def transcribe(self, audio, **kw):
        if self.hang:
            time.sleep(10)
        return iter([type("S", (), {"text": f" {self.name}"})()]), None


def test_stt_uses_gpu_when_available():
    stt = WhisperSTT(model_factory=lambda n, device, compute_type: FakeWhisper(n, device, compute_type),
                     gpu_check=lambda: [])
    assert stt.load() == "cuda:large-v3-turbo"
    assert stt.transcribe(tone()).text == "large-v3-turbo"


def test_stt_falls_back_to_cpu_when_dll_missing():
    stt = WhisperSTT(model_factory=lambda n, device, compute_type: FakeWhisper(n, device, compute_type),
                     gpu_check=lambda: ["cublas64_12.dll"])
    assert stt.load() == "cpu:small" and "cublas64_12.dll" in stt.fallback_reason


def test_stt_falls_back_when_gpu_warmup_hangs():
    def factory(n, device, compute_type):
        return FakeWhisper(n, device, compute_type, hang=(device == "cuda"))
    stt = WhisperSTT(model_factory=factory, gpu_check=lambda: [], warmup_timeout_s=0.3)
    t0 = time.perf_counter()
    assert stt.load() == "cpu:small"
    assert time.perf_counter() - t0 < 2 and "Timeout" in stt.fallback_reason


def test_stt_cuda_only_raises():
    stt = WhisperSTT(device="cuda", model_factory=lambda *a, **k: FakeWhisper("x", "cuda", ""),
                     gpu_check=lambda: ["cudnn_ops64_9.dll"])
    with pytest.raises(STTError):
        stt.load()


def test_run_with_timeout():
    assert run_with_timeout(lambda: 1 + 1, 1) == (True, 2)
    ok, err = run_with_timeout(lambda: time.sleep(2), 0.1)
    assert not ok and isinstance(err, TimeoutError)


# ------------------------------------------------------------------ TTS 대체

def test_fallback_tts_switches_and_stays():
    primary, backup = FakeTTS(fail_on="안"), FakeTTS()
    primary.name, backup.name = "primary", "backup"
    tts = FallbackTTS(primary, backup)
    tts.synthesize("안녕")
    assert tts.name == "backup" and backup.texts == ["안녕"]
    tts.synthesize("두번째")
    assert backup.texts == ["안녕", "두번째"] and primary.texts == []


def test_fallback_tts_without_backup_raises():
    with pytest.raises(TTSError):
        FallbackTTS(FakeTTS(fail_on="x"), None).synthesize("x")


# ------------------------------------------------------------------ AudioClip

def test_audioclip_shapes_and_resample():
    assert AudioClip(np.zeros((1, 100)), 24000).samples.shape == (100,)
    assert AudioClip(np.zeros((100, 2)), 24000).samples.shape == (100,)
    r = AudioClip(np.zeros(24000), 24000).resampled(16000)
    assert r.sample_rate == 16000 and len(r.samples) == 16000


# ------------------------------------------------------------------ 통합: 실제 엔진

@pytest.mark.integration
def test_real_tts_stt_roundtrip():
    """Supertonic으로 만든 한국어 음성을 Whisper가 알아듣는다 (스피커 재생 없음)."""
    from voice.stt_engine import WhisperSTT as RealSTT
    from voice.tts_engine import SupertonicTTS
    from voice.vad_engine import SileroVAD

    clip = SupertonicTTS().synthesize("메모장 열어 줘.")
    assert clip.duration_s > 0.5
    assert SileroVAD().has_speech(clip)
    tr = RealSTT().transcribe(clip)
    assert "메모장" in tr.text, tr


@pytest.mark.integration
def test_real_vad_rejects_silence_and_tone():
    from voice.vad_engine import SileroVAD
    vad = SileroVAD()
    assert not vad.has_speech(AudioClip(np.zeros(SR * 2, dtype=np.float32), SR))
    assert not vad.has_speech(tone(2.0))


@pytest.mark.integration
def test_real_sapi_tts():
    from voice.tts_engine import SapiTTS
    clip = SapiTTS().synthesize("안녕하세요")
    assert clip.duration_s > 0.3


@pytest.mark.integration
def test_real_full_voice_turn(tmp_path):
    """음성 파일 → VAD → STT → 실제 LLM(+DB 저장) → TTS (가짜 플레이어). NFR-03 지연 측정."""
    from app.config import load_config
    from core.assistant import Assistant
    from database.db import open_database
    from database.repositories import ConversationRepository
    from llm.ollama_client import OllamaClient
    from voice.stt_engine import WhisperSTT as RealSTT
    from voice.tts_engine import SupertonicTTS
    from voice.vad_engine import SileroVAD

    cfg = load_config()
    client = OllamaClient.from_config(cfg)
    if not client.health().model_installed:
        pytest.skip("LLM 미설치")
    tts = SupertonicTTS()
    question = tts.synthesize("파이썬에서 리스트와 튜플의 차이를 한 문장으로 알려 줘.")
    db = open_database(tmp_path / "v.db")
    assistant = Assistant(client, ConversationRepository(db), max_turns=10, num_ctx=cfg.llm_num_ctx)
    from llm.ollama_client import ChatMessage
    player = FakePlayer()
    vm = VoiceManager(assistant, FakeRecorder(), RealSTT(), tts, player, SileroVAD(),
                      llm_warmup=lambda: client.chat([ChatMessage("user", "안녕")], options={"num_predict": 1}))
    info = vm.preload()  # 실제 앱처럼 시작 시 준비
    assert all(not v.startswith("실패") for v in info.values()), info
    stt = vm.stt
    turn = vm.process(question)
    db.close()
    assert turn.error is None, turn.error
    assert "리스트" in turn.transcript.text and "튜플" in turn.transcript.text
    assert turn.reply.text and player.played
    msgs = assistant.conversation.messages
    assert msgs[0].input_mode == "voice"
    print("\nVOICE TIMINGS", {k: round(v) for k, v in turn.timings.items()}, "device", stt.device)
    assert turn.timings["first_audio_ms"] < 5000  # NFR-03 [가설] 5초


def test_preload_runs_stt_and_llm_together_then_rewarms():
    """시작 단축: STT 적재 중에 LLM도 같이 데우고, 끝나고 한 번 더 데운다. TTS도 따로 준비된다."""
    import time as _t
    events = []

    class SlowSTT(FakeSTT):
        def load(self):
            events.append("stt-start")
            _t.sleep(0.3)
            events.append("stt-end")
            return "fake"

    def warm():
        events.append("llm")

    vm, _, _ = manager(stt=SlowSTT())
    vm.llm_warmup = warm
    t0 = _t.perf_counter()
    info = vm.preload()
    assert info["stt"] == "fake" and info["llm"] == "ok" and "tts" in info
    assert events.count("llm") == 2
    assert events.index("llm") < events.index("stt-end")       # STT가 끝나기 전에 LLM도 시작
    assert events[-1] == "llm"                                   # STT 뒤 한 번 더
    assert _t.perf_counter() - t0 < 2


def test_preload_reports_llm_failure_without_crashing():
    from llm.errors import AssistantError

    def broken():
        raise AssistantError("Ollama에 연결할 수 없어요.")
    vm, _, _ = manager()
    vm.llm_warmup = broken
    info = vm.preload()
    assert info["llm"].startswith("실패") and info["stt"] == "fake"
