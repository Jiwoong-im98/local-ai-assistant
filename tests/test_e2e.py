"""spec §11.4 통합 테스트 (실제 Ollama·Whisper·Supertonic). `pytest -m integration tests/test_e2e.py`

PC를 실제로 바꾸지 않도록 프로그램 실행·볼륨·브라우저는 가짜 백엔드를 쓴다 (도구 선택·인자·검증 흐름은 실제).
음성 입력은 마이크 대신 TTS로 만든 한국어 음성을 넣는다 (마이크 실측은 사용자 확인).
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import unquote

import pytest

from agent.agent import Agent
from agent.tool_router import ToolRouter
from app.config import load_config
from core.assistant import Assistant
from database.db import open_database
from database.memories import MemoryRepository
from database.repositories import ConversationRepository
from database.task_history import TaskHistoryRepository
from llm.errors import AssistantError
from llm.ollama_client import OllamaClient
from memory.memory_manager import MemoryManager
from security.allowlist import Allowlist
from security.permission_manager import PermissionManager
from security.policy import PermissionLevel
from tests.test_pc_control import FakeOps, FakeVolume
from tools import build_default_registry

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parent.parent


class Env:
    def __init__(self, tmp: Path, host: str | None = None) -> None:
        self.cfg = load_config()
        self.client = OllamaClient.from_config(self.cfg)
        if host:
            self.client = OllamaClient(host, self.cfg.llm_model, num_ctx=self.cfg.llm_num_ctx)
        self.ops, self.volume, self.opened, self.media = FakeOps(), FakeVolume(level=50), [], []
        self.db = open_database(tmp / "e2e.db")
        reg = build_default_registry(Allowlist.default(), PermissionLevel.FILES, process_ops=self.ops,
                                     volume_backend=self.volume, media_sender=lambda v: self.media.append(v) or True,
                                     url_opener=lambda u: self.opened.append(u) or True)
        router = ToolRouter(reg, PermissionManager(lambda r: False, timeout_s=2), TaskHistoryRepository(self.db))
        self.assistant = Assistant(self.client, ConversationRepository(self.db), max_turns=10, num_ctx=4096,
                                   agent=Agent(self.client, reg, router), memory=MemoryManager(MemoryRepository(self.db)))


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    e = Env(tmp_path_factory.mktemp("e2e"))
    if not e.client.health().model_installed:
        pytest.skip("LLM 미설치")
    yield e
    e.db.close()


@pytest.fixture(scope="module")
def voice(env):
    from app.main import build_voice
    v = build_voice(env.cfg, env.assistant)
    v.preload()
    return v


def tools_of(a):
    return [(o.tool_name, o.outcome.value) for o in a.last_tool_outcomes]


def say(voice, text):
    """TTS로 만든 음성을 마이크 입력처럼 넣는다 (소리는 내지 않음)."""
    clip = voice.tts.synthesize(text)
    return voice.process(clip, speak=False)


def say_until(env, voice, text, ok, tries=2):
    """LLM 판단은 확률적이라 (단독 실측 10/10이어도 가끔 빗나감) 새 대화로 tries번까지 시도한다."""
    log = []
    for _ in range(tries):
        env.assistant.new_conversation()
        turn = say(voice, text)
        log.append((turn.transcript.text if turn.transcript else None, tools_of(env.assistant),
                    (turn.reply.text[:60] if turn.reply else repr(turn.error))))
        if turn.error is None and ok(turn):
            return turn
    raise AssertionError(f"{tries}번 모두 실패: {log}")


# ------------------------------------------------------------------ 음성으로 PC 프로그램 실행

def test_voice_opens_program(env, voice):
    turn = say_until(env, voice, "메모장 열어줘.",
                     lambda t: ("open_application", "success") in tools_of(env.assistant))
    assert "메모장" in turn.transcript.text
    assert env.ops.launched[-1] == "notepad"


# ------------------------------------------------------------------ 음성으로 음악 검색 및 재생

def test_voice_searches_music(env, voice):
    env.opened.clear()
    # 실측 12/15: 도구는 매번 부르지만 4B 모델이 검색어를 '이지유'로 바꿔 적는 경우가 있다 (release-report.md)
    say_until(env, voice, "유튜브 뮤직에서 아이유 노래 틀어줘.",
              lambda t: any("아이유" in unquote(u) for u in env.opened), tries=3)
    assert "open_youtube_music" in [n for n, _ in tools_of(env.assistant)]


# ------------------------------------------------------------------ 여러 턴에 걸친 후속 명령

def test_multiturn_followup_volume(env):
    a = env.assistant
    a.new_conversation()
    a.send_text("볼륨 30으로 맞춰줘")
    assert env.volume.level == 30, tools_of(a)
    a.send_text("거기서 조금만 더 올려줘")
    assert env.volume.level > 30, (tools_of(a), env.volume.level)
    a.send_text("음소거 해줘")
    assert env.volume.muted is True, tools_of(a)


# ------------------------------------------------------------------ 인터넷이 끊긴 상태에서 로컬 대화

OFFLINE_SCRIPT = r'''
import sys, os
sys.path.insert(0, sys.argv[1])
from app.config import load_config
from app.main import build_assistant, build_voice
cfg = load_config(env={**os.environ, "DATA_DIR": sys.argv[2]})
a = build_assistant(cfg, approver=None)
v = build_voice(cfg, a)
info = v.preload()
r = a.send_text("안녕, 한 문장으로 인사해줘")
turn = v.process(v.tts.synthesize("지금 몇 시야?"), speak=False)
print("RESULT", info["stt"], info["tts"], bool(r.text), turn.error is None, [o.tool_name for o in a.last_tool_outcomes])
'''


def test_local_chat_and_voice_without_internet(tmp_path):
    """외부 접속을 막고(존재하지 않는 프록시) Ollama(localhost)만 허용한 상태에서 대화·음성이 되는지."""
    env = {**os.environ, "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
           "NO_PROXY": "localhost,127.0.0.1", "PYTHONIOENCODING": "utf-8", "PYTHONWARNINGS": "ignore"}
    r = subprocess.run([sys.executable, "-c", OFFLINE_SCRIPT, str(ROOT), str(tmp_path)], env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=400, shell=False)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT")), "")
    assert line, r.stderr[-2000:]
    _, stt, tts, replied, voice_ok, tools = line.split(" ", 5)
    assert stt.startswith(("cuda:", "cpu:")) and tts in ("supertonic", "sapi")
    assert replied == "True" and voice_ok == "True" and "get_current_time" in tools


# ------------------------------------------------------------------ Ollama 종료 및 재시작 복구

class TcpRelay:
    """127.0.0.1:임의포트 → Ollama 중계. stop()/start()로 'Ollama가 꺼졌다 켜짐'을 흉내낸다."""

    def __init__(self, target=("127.0.0.1", 11434)):
        self.target = target
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.server = None
        self.conns: list[socket.socket] = []
        self.lock = threading.Lock()

    def start(self):
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", self.port))
        self.server.listen(8)
        threading.Thread(target=self._accept, args=(self.server,), daemon=True).start()

    def stop(self):
        """대기 소켓과 이미 열린 연결을 모두 닫는다 (켜져 있던 HTTP keep-alive 연결도 끊김)."""
        if self.server:
            self.server.close()
            self.server = None
        with self.lock:
            conns, self.conns = self.conns, []
        for s in conns:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def _accept(self, server):
        while True:
            try:
                c, _ = server.accept()
            except OSError:
                return
            u = socket.create_connection(self.target)
            with self.lock:
                self.conns += [c, u]
            for a, b in ((c, u), (u, c)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass


def test_recovers_after_ollama_restart(tmp_path):
    relay = TcpRelay()
    relay.start()
    e = Env(tmp_path, host=f"http://127.0.0.1:{relay.port}")
    try:
        if not e.client.health().model_installed:
            pytest.skip("LLM 미설치")
        a = e.assistant
        assert a.send_text("안녕, 짧게 인사해줘").text

        relay.stop()                                                     # Ollama가 꺼짐
        with pytest.raises(AssistantError) as ei:
            a.send_text("내 말 들려?")
        assert "Ollama" in ei.value.user_message or "연결" in ei.value.user_message
        assert e.client.health().error is not None

        relay.start()                                                    # 다시 켜짐 → 같은 Assistant로 계속
        r = a.send_text("이제 들려? 짧게 대답해줘")
        assert r.text and not r.cancelled
        msgs = a.open_conversation(a.current_conversation_id)
        assert [m.status for m in msgs if m.role == "assistant"] == ["ok", "error", "ok"]
    finally:
        relay.stop()
        e.db.close()
