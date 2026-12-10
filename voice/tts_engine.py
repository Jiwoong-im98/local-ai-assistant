"""음성 합성 — Supertonic 3 우선, Windows SAPI(Heami) 대체 (engine-selection.md).

LLM 응답을 문장 단위로 나눠 첫 문장부터 합성·재생한다 (TRD §5.3).
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Protocol

from voice.audio import AudioClip, TTSError

log = logging.getLogger(__name__)


class TTS(Protocol):
    name: str

    def synthesize(self, text: str) -> AudioClip: ...


# --------------------------------------------------------------------------- 텍스트 정리

_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
_URL = re.compile(r"https?://\S+")
_MD = re.compile(r"(\*\*|__|`{1,3}|^#{1,6}\s*|^\s*[-*+]\s+|^\s*\d+\.\s+)", re.MULTILINE)
_SENT_END = re.compile(r"([.!?。！？…]+[\"')\]]*)(\s+|$)|\n+")


def clean_for_tts(text: str) -> str:
    """읽을 필요 없는 마크다운·이모지·URL을 지운다."""
    text = _URL.sub("링크", text)
    text = _MD.sub("", text)
    text = _EMOJI.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


class SentenceSplitter:
    """스트리밍 토큰을 받아 완성된 문장을 돌려준다."""

    def __init__(self, min_chars: int = 2, first_soft_limit: int = 20) -> None:
        """first_soft_limit: 첫 조각이 이 글자 수를 넘으면 쉼표에서 먼저 끊는다.
        합성 시간이 길이에 비례해 (58자 2.0s, 22자 1.2s 실측) 첫 소리를 앞당기기 위함."""
        self._buf = ""
        self.min_chars = min_chars
        self.first_soft_limit = first_soft_limit
        self._emitted = 0

    def _emit(self, piece: str, out: list[str]) -> None:
        cleaned = clean_for_tts(piece)
        if len(cleaned) >= self.min_chars:
            out.append(cleaned)
            self._emitted += 1

    def feed(self, token: str) -> list[str]:
        self._buf += token
        out: list[str] = []
        while True:
            m = _SENT_END.search(self._buf)
            # 문장 끝 기호가 버퍼 맨 끝이면 다음 토큰을 기다린다 ("3.5" 같은 숫자 보호)
            if not m or (m.end() == len(self._buf) and not m.group(0).isspace() and m.group(2) == ""):
                if self._emitted == 0 and self.first_soft_limit and len(self._buf) > self.first_soft_limit:
                    cut = self._buf.rfind(", ")
                    if cut >= 6:
                        piece, self._buf = self._buf[:cut + 1], self._buf[cut + 2:]
                        self._emit(piece, out)
                        continue
                break
            sentence, self._buf = self._buf[:m.end()], self._buf[m.end():]
            if self._emitted == 0 and self.first_soft_limit and len(sentence.strip()) > self.first_soft_limit:
                cut = sentence.rfind(", ")
                if cut >= 6:
                    self._emit(sentence[:cut + 1], out)
                    sentence = sentence[cut + 2:]
            self._emit(sentence, out)
        return out

    def flush(self) -> list[str]:
        rest, self._buf = clean_for_tts(self._buf), ""
        return [rest] if len(rest) >= self.min_chars else []


# --------------------------------------------------------------------------- 엔진

class SupertonicTTS:
    name = "supertonic"

    def __init__(self, model: str = "supertonic-3", voice: str = "F1", lang: str = "ko",
                 speed: float = 1.05) -> None:
        self.model_name = model
        self.voice = voice
        self.lang = lang
        self.speed = speed
        self._tts = None
        self._style = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            if self._tts is not None:
                return
            try:
                from supertonic import TTS as _TTS
                self._tts = _TTS(model=self.model_name)
                self._style = self._tts.get_voice_style(self.voice)
            except Exception as e:  # noqa: BLE001
                self._tts = None
                raise TTSError("음성 합성 엔진(Supertonic)을 불러오지 못했어요.", f"{type(e).__name__}: {e}") from e

    def synthesize(self, text: str) -> AudioClip:
        self.load()
        try:
            with self._lock:  # ONNX 세션 동시 호출 방지
                wav, _ = self._tts.synthesize(text, voice_style=self._style, lang=self.lang, speed=self.speed)
            return AudioClip(wav, self._tts.sample_rate)
        except Exception as e:  # noqa: BLE001
            raise TTSError("음성을 만드는 중 오류가 났어요.", f"{type(e).__name__}: {e}") from e


class SapiTTS:
    """Windows 내장 음성 (System.Speech). 추가 설치가 필요 없는 대체 엔진."""

    name = "sapi"

    # 음성 이름은 PowerShell 명령문에 들어가므로 글자·숫자·공백·괄호·하이픈만 허용 (Phase 8 보안 점검)
    _VOICE_RE = re.compile(r"^[\w ()\-]{1,64}$")

    def __init__(self, voice: str = "Microsoft Heami Desktop", timeout_s: float = 30.0) -> None:
        if not self._VOICE_RE.match(voice):
            raise TTSError("Windows 음성 이름이 올바르지 않아요.", repr(voice))
        self.voice = voice
        self.timeout_s = timeout_s

    @staticmethod
    def _powershell() -> str:
        """PATH가 아니라 Windows 폴더의 powershell.exe를 쓴다 (같은 이름의 다른 프로그램이 먼저 잡히지 않게)."""
        root = os.environ.get("SystemRoot", r"C:\Windows")
        exe = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not exe.is_file():
            raise TTSError("Windows PowerShell을 찾을 수 없어요.", str(exe))
        return str(exe)

    @staticmethod
    def _quote(value: object) -> str:
        """PowerShell 작은따옴표 문자열 (안의 ' 는 '' 로)."""
        return "'" + str(value).replace("'", "''") + "'"

    def synthesize(self, text: str) -> AudioClip:
        if os.name != "nt":
            raise TTSError("Windows 음성은 Windows에서만 쓸 수 있어요.")
        with tempfile.TemporaryDirectory() as td:
            txt, wav = Path(td) / "t.txt", Path(td) / "o.wav"
            txt.write_text(text, encoding="utf-8")  # 읽을 문장은 명령문이 아니라 파일로 넘긴다
            ps = ("Add-Type -AssemblyName System.Speech;"
                  "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                  f"$s.SelectVoice({self._quote(self.voice)});"
                  f"$s.SetOutputToWaveFile({self._quote(wav)});"
                  f"$s.Speak((Get-Content -Raw -Encoding UTF8 -LiteralPath {self._quote(txt)}));$s.Dispose()")
            try:
                r = subprocess.run([self._powershell(), "-NoProfile", "-NonInteractive", "-Command", ps],
                                   capture_output=True, timeout=self.timeout_s, shell=False)
            except subprocess.TimeoutExpired as e:
                raise TTSError("Windows 음성 합성이 시간 안에 끝나지 않았어요.", str(e)) from e
            if r.returncode != 0 or not wav.exists():
                raise TTSError("Windows 음성(Heami)으로 합성하지 못했어요.",
                               r.stderr.decode("utf-8", "replace")[:300])
            return AudioClip.from_file(str(wav))


class FallbackTTS:
    """기본 엔진이 실패하면 대체 엔진으로 바꾸고, 이후에도 대체 엔진을 쓴다."""

    def __init__(self, primary: TTS, fallback: TTS | None) -> None:
        self.primary = primary
        self.fallback = fallback
        self.active: TTS = primary
        self.fallback_reason = ""

    @property
    def name(self) -> str:
        return self.active.name

    def load(self) -> None:
        load = getattr(self.primary, "load", None)
        if callable(load) and self.active is self.primary:
            try:
                load()
            except TTSError as e:
                self._switch(e)

    def _switch(self, e: TTSError) -> None:
        if self.fallback is None or self.active is self.fallback:
            raise e
        self.fallback_reason = str(e)
        log.warning("TTS 대체 엔진으로 전환 (%s → %s): %s", self.primary.name, self.fallback.name, e)
        self.active = self.fallback

    def synthesize(self, text: str) -> AudioClip:
        try:
            return self.active.synthesize(text)
        except TTSError as e:
            self._switch(e)
            return self.active.synthesize(text)
