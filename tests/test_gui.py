"""GUI: 반응성, 스트리밍, 중단, 승인 다이얼로그, 오류 표시, 기록, 음성 PTT, 설정 (오프스크린 + 가짜 엔진)."""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtCore import QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from agent.agent import Agent  # noqa: E402
from agent.schemas import NoArgs, RiskLevel, ToolResult, ToolSpec  # noqa: E402
from agent.tool_registry import ToolRegistry  # noqa: E402
from agent.tool_router import ToolRouter  # noqa: E402
from core.assistant import Assistant  # noqa: E402
from database.db import open_database  # noqa: E402
from database.memories import MemoryRepository  # noqa: E402
from database.settings import SettingsRepository, ToolPermissionRepository  # noqa: E402
from memory.memory_manager import MemoryManager  # noqa: E402
from database.repositories import ConversationRepository  # noqa: E402
from database.task_history import TaskHistoryRepository  # noqa: E402
from gui.bridge import Bridge, LateApprover  # noqa: E402
from gui.main_window import MainWindow  # noqa: E402
from llm.errors import LLMUnavailableError  # noqa: E402
from llm.ollama_client import ChatResult, ChatStats, ToolCall  # noqa: E402
from security.permission_manager import PermissionManager  # noqa: E402
from voice.audio import AudioClip, Transcript  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def wait_until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)  # QTest.qWait는 GIL을 잡고 기다려 워커 스레드를 굶긴다
    return cond()


# ------------------------------------------------------------------ 가짜 LLM

class FakeLLM:
    model = "fake-model"

    def __init__(self, script=None, delay=0.0, error=None):
        self.script = list(script or [])  # ChatResult 목록 (tool 루프용) — 비면 기본 답
        self.delay, self.error = delay, error
        self.calls = 0

    def list_models(self):
        return ["fake-model", "other-model"]

    def health(self):
        return type("H", (), {"error": None})()

    def chat(self, messages, *, on_token=None, on_thinking=None, cancel=None, tools=None, **kw):
        self.calls += 1
        if self.error:
            raise self.error
        r = self.script.pop(0) if self.script else ChatResult("안녕하세요. 반가워요.", ChatStats())
        if r.tool_calls:
            return r
        parts = [r.text[i:i + 3] for i in range(0, len(r.text), 3)]
        got = []
        for p in parts:
            if cancel is not None and cancel.is_set():
                return ChatResult("".join(got), None, cancelled=True)
            time.sleep(self.delay)
            got.append(p)
            if on_token:
                on_token(p)
        return ChatResult("".join(got), ChatStats())


class Calls:
    def __init__(self):
        self.log = []


def build(tmp_path, llm, *, timeout_s=5.0, calls=None, voice_factory=None, db_name="g.db"):
    db = open_database(tmp_path / db_name)
    approver = LateApprover()
    reg = ToolRegistry()
    calls = calls if calls is not None else Calls()
    reg.register(ToolSpec("probe_copy", "시험용 복사", NoArgs, RiskLevel.MEDIUM,
                          lambda a: calls.log.append("copied") or ToolResult(True, True, "복사했어요"),
                          summary=lambda a: "시험 파일 복사"))
    router = ToolRouter(reg, PermissionManager(approver, timeout_s=timeout_s), TaskHistoryRepository(db))
    a = Assistant(llm, ConversationRepository(db), max_turns=10, num_ctx=4096, agent=Agent(llm, reg, router),
                  memory=MemoryManager(MemoryRepository(db)), settings=SettingsRepository(db),
                  tool_permissions=ToolPermissionRepository(db))
    a.apply_saved_tool_restrictions()
    router._conversation_id = lambda: a.current_conversation_id
    from tools.desktop import TimerManager
    a.timers = TimerManager(start=False)          # 실제 스레드 타이머 없이 fire()로 울림
    bridge = Bridge()
    approver.bridge = bridge
    cfg = type("Cfg", (), {"tts_for_text": False, "tts_voice": "F1"})()
    win = MainWindow(cfg, a, bridge=bridge, voice_factory=voice_factory,
                     safety_info={"level": "2 (파일·종료)", "roots": ["문서"], "apps": ["메모장"]})
    win.show()
    return win, a, db, calls


@pytest.fixture
def make(qapp, tmp_path):
    made = []

    def _make(llm, **kw):
        win, a, db, calls = build(tmp_path, llm, **kw)
        made.append((win, db))
        return win, a, calls

    yield _make
    for win, db in made:
        win.close()
        wait_until(lambda: not win.bridge.busy, 5)
        db.close()
        dispose(win)


def dispose(widget) -> None:
    """창을 Qt 이벤트 루프의 안전한 시점에 지운다. 닫기만 하고 두면 Python GC가 아무 때나(애니메이션 타이머
    처리 도중에도) C++ 객체를 지워 비정상 종료할 수 있다 (HUD 개편 후 실측)."""
    from PySide6.QtCore import QCoreApplication, QEvent
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


# ------------------------------------------------------------------ 텍스트 대화

def test_ui_stays_responsive_while_generating(make):
    """생성 중에도 이벤트 루프가 돈다 (spec §7: 메인 스레드에서 추론 금지)."""
    win, a, _ = make(FakeLLM(delay=0.3))
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start(20)
    t0 = time.monotonic()
    win.chat.input.setPlainText("안녕")
    QTest.keyClick(win.chat.input, Qt.Key.Key_Return)
    assert not win.chat.send_btn.isEnabled() and win.chat.cancel_btn.isEnabled()
    assert wait_until(lambda: not win.bridge.busy, 10)
    timer.stop()
    elapsed = time.monotonic() - t0
    assert elapsed > 0.9                       # 실제로 오래 걸린 작업이었고
    gaps = np.diff(ticks)
    assert len(ticks) >= elapsed / 0.02 * 0.5 and gaps.max() < 0.3  # 그동안 화면이 멈추지 않았다
    assert win.chat.view.texts("user") == ["안녕"]
    assert win.chat.view.texts("assistant")[-1] == "안녕하세요. 반가워요."
    assert win.chat.send_btn.isEnabled()
    assert win.history.count() == 1


def test_streaming_shows_partial_text(make):
    win, _, _ = make(FakeLLM(script=[ChatResult("가나다라마바사아자차카타파하")], delay=0.1))
    win.send_text("글자")
    assert wait_until(lambda: 0 < len(win.chat.view.texts("assistant")[-1]) < 14 and
                      win.chat.view.texts("assistant")[-1] != "…", 5)
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert win.chat.view.texts("assistant")[-1] == "가나다라마바사아자차카타파하"


def test_cancel_button_stops_generation(make):
    win, a, _ = make(FakeLLM(script=[ChatResult("가" * 300)], delay=0.05))
    win.send_text("길게")
    assert wait_until(lambda: len(win.chat.view.texts("assistant")[-1]) > 3, 5)
    QTest.mouseClick(win.chat.cancel_btn, Qt.MouseButton.LeftButton)
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert "⏹" in win.chat.view.texts("assistant")[-1]
    assert a.conversation.messages[-1].status == "cancelled"


def test_llm_error_is_shown(make):
    win, _, _ = make(FakeLLM(error=LLMUnavailableError("http://localhost:11434")))
    win.send_text("안녕")
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert any("Ollama" in t for t in win.chat.view.texts("error"))
    assert win.chat.send_btn.isEnabled()


# ------------------------------------------------------------------ 승인

def tool_script():
    return [ChatResult("", tool_calls=[ToolCall("probe_copy", {})]), ChatResult("처리했어요.")]


def wait_dialog(win):
    assert wait_until(lambda: bool(win._pending_dialogs), 5)
    return win._pending_dialogs[0]


def test_approval_dialog_run(make):
    win, _, calls = make(FakeLLM(script=tool_script()))
    win.send_text("복사해 줘")
    dlg = wait_dialog(win)
    assert dlg.summary.text() == "시험 파일 복사" and dlg.cancel_btn.isDefault()
    assert "승인 대기" in win.tasks.current.text()
    assert win.character.mood == "curious"       # 고라가 물어보는 얼굴
    assert calls.log == []                       # 승인 전에는 실행 안 됨
    QTest.mouseClick(dlg.run_btn, Qt.MouseButton.LeftButton)
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert calls.log == ["copied"]
    assert any(t.startswith("✓ [probe_copy]") for t in win.chat.view.texts("tool"))
    assert win.tasks.table.rowCount() == 1 and "완료" in win.tasks.table.item(0, 2).text()
    assert win.character.mood == "cheer"         # 성공 표정이 잠깐 남음


def test_approval_dialog_cancel_and_enter_key(make):
    win, _, calls = make(FakeLLM(script=tool_script()))
    win.send_text("복사해 줘")
    dlg = wait_dialog(win)
    QTest.keyClick(dlg, Qt.Key.Key_Return)       # Enter는 기본 버튼 = 취소
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert calls.log == []
    assert any(t.startswith("🚫 [probe_copy]") for t in win.chat.view.texts("tool"))
    assert win.character.mood == "sad"


def test_approval_dialog_times_out(make):
    win, _, calls = make(FakeLLM(script=tool_script()), timeout_s=1.0)
    win.send_text("복사해 줘")
    wait_dialog(win)
    assert wait_until(lambda: not win.bridge.busy, 6)
    assert calls.log == [] and not win._pending_dialogs


# ------------------------------------------------------------------ 기록·작업·설정

def test_history_new_and_reopen(make):
    win, a, _ = make(FakeLLM())
    win.send_text("첫 대화")
    assert wait_until(lambda: not win.bridge.busy, 5)
    first_id = a.current_conversation_id
    win.new_conversation()
    win.send_text("두 번째")
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert win.history.count() == 2
    item = next(win.history.item(i) for i in range(win.history.count())
                if win.history.item(i).data(Qt.ItemDataRole.UserRole) == first_id)
    win._open_item(item)
    assert win.chat.view.texts("user") == ["첫 대화"] and a.current_conversation_id == first_id


def test_settings_apply_and_models_loaded(make):
    win, a, _ = make(FakeLLM())
    assert wait_until(lambda: win.settings.model.count() == 2, 5)
    win.settings.model.setCurrentText("other-model")
    win.settings.tts_for_text.setChecked(True)
    QTest.mouseClick(win.settings.apply_btn, Qt.MouseButton.LeftButton)
    assert a.client.model == "other-model" and win.tts_for_text
    assert "other-model" in win.settings.notice.text()
    assert win.settings.level_label.text().startswith("2")


def test_busy_blocks_second_send(make):
    win, _, _ = make(FakeLLM(delay=0.1))
    win.send_text("하나")
    win.send_text("둘")  # 무시되어야 함
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert win.chat.view.texts("user") == ["하나"]


# ------------------------------------------------------------------ 음성

class FakeVoice:
    def __init__(self, assistant):
        self.assistant = assistant
        self.on_state = None
        self.recording = False
        self.stopped_speaking = 0
        self.recorder = type("R", (), {"check_device": staticmethod(lambda: "가짜 마이크")})()
        self.tts = object()

    def _state(self, s):
        if self.on_state:
            self.on_state(type("S", (), {"value": s})())

    def preload(self):
        return {"stt": "cuda:fake", "tts": "fake"}

    def start_recording(self):
        self.recording = True
        self._state("녹음 중")

    def stop_recording(self):
        self.recording = False
        self._state("대기")
        return AudioClip(np.zeros(16000, dtype=np.float32), 16000)

    def process(self, clip, *, on_token=None, on_transcript=None, cancel=None):
        self._state("인식 중")
        on_transcript(Transcript("지금 몇 시야", 1.0, 10, "fake"))
        self._state("생각 중")
        r = self.assistant.send_text("지금 몇 시야", on_token=on_token, cancel=cancel, input_mode="voice")
        self._state("말하는 중")
        self._state("대기")
        return type("Turn", (), {"reply": r, "error": None, "timings": {"stt_ms": 300, "first_audio_ms": 1400}})()

    def stop_speaking(self):
        self.stopped_speaking += 1


def test_voice_ptt_states_and_reply(qapp, tmp_path):
    states = []
    db_holder = {}

    def factory():
        return FakeVoice(db_holder["assistant"])

    llm = FakeLLM()
    db = open_database(tmp_path / "v.db")
    a = Assistant(llm, ConversationRepository(db), max_turns=10, num_ctx=4096)
    db_holder["assistant"] = a
    bridge = Bridge()
    cfg = type("Cfg", (), {"tts_for_text": False, "tts_voice": "F1"})()
    win = MainWindow(cfg, a, bridge=bridge, voice_factory=factory)
    bridge.voice_state.connect(states.append)
    win.show()
    try:
        assert wait_until(lambda: "cuda:fake" in win.voice_info.text(), 5)
        assert win.voice_w.button.isEnabled() and "가짜 마이크" in win.voice_w.device_label.text()
        QTest.mousePress(win.voice_w.button, Qt.MouseButton.LeftButton)
        assert win.voice.recording and "녹음 중" in win.voice_w.state_label.text()
        QTest.mouseRelease(win.voice_w.button, Qt.MouseButton.LeftButton)
        assert wait_until(lambda: not bridge.busy, 5)
        QApplication.processEvents()
        assert win.chat.view.texts("user") == ["🎙 지금 몇 시야"]
        assert win.chat.view.texts("assistant")[-1] == "안녕하세요. 반가워요."
        assert {"인식 중", "생각 중", "말하는 중"} <= set(states)
        assert a.conversation.messages[0].input_mode == "voice"
        assert any("첫 소리 1.4s" in t for t in win.chat.view.texts("info"))
        # F9 누르고 있기
        # 입력창에 보낸 F9가 창까지 올라와 녹음을 시작·끝낸다 (자동 반복은 무시)
        QApplication.sendEvent(win.chat.input, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F9,
                                                         Qt.KeyboardModifier.NoModifier))
        assert win.voice.recording and win.recording
        QApplication.sendEvent(win.chat.input, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F9,
                                                         Qt.KeyboardModifier.NoModifier, "", True))
        QApplication.sendEvent(win.chat.input, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_F9,
                                                         Qt.KeyboardModifier.NoModifier))
        assert not win.recording
        assert wait_until(lambda: not bridge.busy, 5)
        # 중단 버튼은 말하기도 멈춘다
        win.cancel()
        assert win.voice.stopped_speaking >= 1
    finally:
        win.close()
        db.close()
        dispose(win)


def test_voice_unavailable_disables_button(make):
    win, _, _ = make(FakeLLM(), voice_factory=None)
    assert not win.voice_w.button.isEnabled() and "사용 불가" in win.voice_w.state_label.text()


def test_bridge_job_runs_off_main_thread(qapp):
    bridge = Bridge()
    main = threading.get_ident()
    got = []
    bridge.job_done.connect(lambda tag, r, e: got.append((tag, r, e)))
    bridge.run_job("t", threading.get_ident)
    assert wait_until(lambda: bool(got), 3)
    assert got[0][0] == "t" and got[0][1] != main and got[0][2] is None


# ------------------------------------------------------------------ 캐릭터 고라

def test_character_assets_exist():
    from gui.character import ASSETS, MOODS, STATE_MOOD
    for mood in set(MOODS) | {m for m, _ in STATE_MOOD.values()} | {"hero", "app_icon"}:
        assert (ASSETS / f"{mood}.png").is_file(), mood


def test_character_follows_state(qapp):
    from gui.character import CharacterPanel
    c = CharacterPanel(size=80)
    assert c.mood == "neutral" and c.face.pixmap() is not None and not c.face.pixmap().isNull()
    for state, mood in [("녹음 중", "listening"), ("생각 중", "thinking"), ("말하는 중", "happy"), ("오류", "sad")]:
        c.set_state(state)
        assert c.mood == mood, state
    c.set_state("대기")
    c.flash("cheer", "해냈어요!", ms=50)
    assert c.mood == "cheer" and c.says.text() == "해냈어요!"
    assert wait_until(lambda: c.mood == "neutral", 2)   # 잠깐 뒤 기본 표정으로
    c._doze()
    assert c.mood == "sleepy"
    c.wake()
    assert c.mood == "neutral"
    dispose(c)


def test_character_thinks_during_turn(make):
    win, _, _ = make(FakeLLM(delay=0.4))
    win.send_text("안녕")
    assert win.character.mood == "thinking"
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert win.character.mood == "neutral"


# ------------------------------------------------------------------ Phase 7: 기억·설정 저장·도구 제한·이력 필터

def test_memory_tab_add_edit_delete(make, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    win, a, _ = make(FakeLLM())
    mw = win.memories
    mw.new_text.setText("아침에는 재즈를 즐겨 듣는다")
    QTest.mouseClick(mw.add_btn, Qt.MouseButton.LeftButton)
    assert [m.content for m in a.memory.list()] == ["아침에는 재즈를 즐겨 듣는다"]
    assert mw.table.rowCount() == 1 and mw.new_text.text() == ""

    mw.new_text.setText("내 비밀번호는 abcd1234")                    # 민감 정보는 거부
    QTest.mouseClick(mw.add_btn, Qt.MouseButton.LeftButton)
    assert "민감한" in mw.notice.text() and len(a.memory.list()) == 1

    mw.table.setCurrentCell(0, 0)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", staticmethod(lambda *a_, **k: ("아침에는 클래식을 듣는다", True)))
    QTest.mouseClick(mw.edit_btn, Qt.MouseButton.LeftButton)
    assert a.memory.list()[0].content == "아침에는 클래식을 듣는다"

    mw.search.setText("재즈")                                          # 찾기
    assert mw.table.rowCount() == 0
    mw.search.setText("")
    mw.table.setCurrentCell(0, 0)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a_, **k: QMessageBox.StandardButton.Yes))
    QTest.mouseClick(mw.del_btn, Qt.MouseButton.LeftButton)
    assert a.memory.list() == [] and mw.table.rowCount() == 0


def test_relevant_memory_shown_in_chat(make):
    win, a, _ = make(FakeLLM())
    a.memory.add("아침에는 재즈를 즐겨 듣는다")
    win.send_text("아침 음악 틀어줘")
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert any(t.startswith("📌 기억 1개 참고") for t in win.chat.view.texts("info"))
    win.send_text("안녕")
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert sum(t.startswith("📌") for t in win.chat.view.texts("info")) == 1


def test_settings_saved_and_restored_after_restart(qapp, tmp_path):
    win, a, db, _ = build(tmp_path, FakeLLM(), db_name="r.db")
    win.settings.voice.setCurrentText("M3")
    win.settings.tts_for_text.setChecked(True)
    QTest.mouseClick(win.settings.apply_btn, Qt.MouseButton.LeftButton)
    assert "저장" in win.settings.notice.text()
    win.resize(760, 560)  # 오프스크린 가상 화면(800×600) 안의 크기
    qapp.processEvents()
    win.close()
    db.close()
    dispose(win)

    win2, a2, db2, _ = build(tmp_path, FakeLLM(), db_name="r.db")     # 다시 켬
    try:
        assert win2.settings.voice.currentText() == "M3" and win2.settings.tts_for_text.isChecked()
        assert win2.tts_for_text is True and win2.tts_voice == "M3"
        assert (win2.width(), win2.height()) == (760, 560)
        assert a2.settings.load()["llm_model"] == "fake-model"
    finally:
        win2.close()
        db2.close()
        dispose(win2)


def test_tool_toggle_in_settings(make):
    win, a, calls = make(FakeLLM(script=tool_script()))
    table = win.settings.tools
    row = next(i for i in range(table.rowCount()) if table.item(i, 0).text() == "probe_copy")
    assert table.item(row, 2).checkState() == Qt.CheckState.Checked                 # 원래 승인 필요 → 고정
    assert not (table.item(row, 2).flags() & Qt.ItemFlag.ItemIsEnabled)
    table.item(row, 1).setCheckState(Qt.CheckState.Unchecked)                         # 끄기
    assert "probe_copy" not in a.agent.registry.names()
    win.send_text("복사해 줘")
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert calls.log == [] and not win._pending_dialogs                               # 실행·승인 요청 없음
    assert not a.tools_enabled                                                        # 남은 도구 0 → 도구 없이 대화


def test_task_history_filters(make):
    win, a, _ = make(FakeLLM(script=tool_script()))
    win.send_text("복사해 줘")
    QTest.keyClick(wait_dialog(win), Qt.Key.Key_Return)                               # 거부
    assert wait_until(lambda: not win.bridge.busy, 5)
    a.agent.router.history.add(tool_name="get_volume", args={}, outcome="success", ok=True, verified=True,
                               message="볼륨 30")
    win.refresh_tasks()
    tw = win.tasks
    assert len(tw.visible_records()) == 2
    tw.filter.setCurrentText("거부·중단")
    assert [r.tool_name for r in tw.visible_records()] == ["probe_copy"] and tw.table.rowCount() == 1
    tw.filter.setCurrentText("전체")
    tw.tool_filter.setCurrentText("get_volume")
    assert [r.outcome for r in tw.visible_records()] == ["success"]


# ------------------------------------------------------------------ 호출어 ("고라야")

class WakeFakeVoice(FakeVoice):
    def __init__(self, assistant):
        super().__init__(assistant)
        self.state = type("S", (), {"value": "대기"})()
        self.heard_text = ""
        self.acks = 0
        self.replies = []
        self.recorder.device = None

    def hear(self, clip, follow_up=False, barge_in=False):
        from voice.voice_manager import WakeHit
        from voice.wake import follow_up_command, strip_wake
        cmd = follow_up_command(self.heard_text) if (follow_up and not barge_in) else strip_wake(self.heard_text)
        return None if cmd is None else WakeHit(cmd, Transcript(self.heard_text, 1.0, 10, "fake"))

    def acknowledge(self, text="네?"):
        self.acks += 1

    def speak_reply(self, text, *, on_token=None, cancel=None, mode="text"):
        self.replies.append((text, mode))
        r = self.assistant.send_text(text, on_token=on_token, cancel=cancel, input_mode=mode)
        return type("Turn", (), {"reply": r, "error": None, "timings": {}})()


class FakeListener:
    made = []

    def __init__(self, on_utterance, *, device=None, paused=None, on_silent=None):
        self.on_utterance, self.paused, self.on_silent = on_utterance, paused, on_silent
        self.running = False
        FakeListener.made.append(self)

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def say(self, voice, text):
        """듣기 스레드에서 말이 잘려 들어온 것처럼."""
        import threading as _th
        voice.heard_text = text
        t = _th.Thread(target=self.on_utterance, args=(AudioClip(np.zeros(16000, np.float32), 16000),))
        t.start()
        t.join()


def test_wake_word_mode_calls_gora_without_f9(make):
    win, a, _ = make(FakeLLM(), voice_factory=lambda: WakeFakeVoice(None))
    win.voice.assistant = a
    FakeListener.made.clear()
    win._wake_factory = FakeListener
    assert wait_until(lambda: win._voice_ready, 5)
    assert win.wake_listener is None and not win.voice_w.wake_label.isVisible()   # 기본은 꺼짐
    win.settings.wake.setChecked(True)
    listener = win.wake_listener
    assert listener is FakeListener.made[-1] and listener.running
    assert a.settings.get("wake_word") is True
    QApplication.processEvents()
    assert "고라야" in win.voice_w.wake_label.text()
    voice = win.voice

    # 1) 호출어가 없는 말은 무시
    listener.say(voice, "오늘 날씨 좋다")
    QApplication.processEvents()
    assert win.chat.view.texts("user") == [] and not win.bridge.busy

    # 2) "고라야 + 명령" → 바로 실행 (음성 모드), 처리 중에는 듣기 쉼
    listener.say(voice, "고라야 볼륨 20으로 해줘")
    assert wait_until(lambda: win.chat.view.texts("user") == ["🎙 볼륨 20으로 해줘"], 5)
    assert wait_until(lambda: not win.bridge.busy, 5)
    assert voice.replies[-1] == ("볼륨 20으로 해줘", "voice")
    assert a.conversation.messages[0].input_mode == "voice"
    # 3) 대답 직후에는 호출어 없이 이어 말하기
    QApplication.processEvents()
    assert win._follow_until > time.monotonic() and "이어서" in win.voice_w.wake_label.text()
    assert listener.paused()          # 고라 목소리 끝자락은 잠깐 듣지 않음
    win._wake_mute_until = 0
    listener.say(voice, "다음 곡 틀어줘")
    assert wait_until(lambda: win.chat.view.texts("user")[-1:] == ["🎙 다음 곡 틀어줘"], 5)
    assert wait_until(lambda: not win.bridge.busy, 5)

    # 4) 이어 말하기 시간이 지나면 다시 호출어가 필요, "고라야"만 부르면 "네?"
    win._follow_until = win._wake_mute_until = 0
    listener.say(voice, "다음 곡 틀어줘")
    QApplication.processEvents()
    assert len(win.chat.view.texts("user")) == 2
    listener.say(voice, "고라야")
    assert wait_until(lambda: voice.acks == 1 and not win._acking, 5)
    assert win._follow_until > time.monotonic()

    # 5) 무음 마이크 경고, 끄면 듣기 중단·저장
    win.bridge.wake_silent.emit()
    QApplication.processEvents()
    assert any("소리가 전혀" in t for t in win.chat.view.texts("error"))
    win.settings.wake.setChecked(False)
    assert win.wake_listener is None and not listener.running
    assert a.settings.get("wake_word") is False
    QApplication.processEvents()
    assert not win.voice_w.wake_label.isVisible()


def test_wake_word_restored_on_restart_and_paused_while_recording(make):
    win, a, _ = make(FakeLLM(), voice_factory=lambda: WakeFakeVoice(None))
    a.settings.set("wake_word", True)
    win2, a2, _ = make(FakeLLM(), voice_factory=lambda: WakeFakeVoice(None), db_name="g.db")
    # 같은 DB를 다시 열면 저장된 켜짐 상태로 시작 (음성 준비가 끝나면 듣기 시작)
    assert win2.wake_on and win2.settings.wake.isChecked()
    win.close()
    win2.voice.assistant = a2
    FakeListener.made.clear()
    win2._wake_factory = FakeListener
    assert wait_until(lambda: win2.wake_listener is not None, 5)
    listener = win2.wake_listener
    assert not listener.paused()
    win2.start_recording()           # F9 녹음 중에는 듣지 않음
    assert listener.paused()
    win2.stop_recording()
    assert wait_until(lambda: not win2.bridge.busy, 5)


class SlowVoice(WakeFakeVoice):
    """대답(말하기)이 cancel될 때까지 이어지는 가짜 음성."""

    def speak_reply(self, text, *, on_token=None, cancel=None, mode="text"):
        self.replies.append((text, mode))
        self.state = type("S", (), {"value": "말하는 중"})()
        cancel.wait(5)
        self.state = type("S", (), {"value": "대기"})()
        r = ChatResult("", cancelled=True)
        return type("Turn", (), {"reply": r, "error": None, "timings": {}})()


def test_barge_in_with_wake_word_and_f9(make):
    win, a, _ = make(FakeLLM(), voice_factory=lambda: SlowVoice(None))
    win.voice.assistant = a
    FakeListener.made.clear()
    win._wake_factory = FakeListener
    assert wait_until(lambda: win._voice_ready, 5)
    win.settings.wake.setChecked(True)
    listener, voice = win.wake_listener, win.voice

    listener.say(voice, "고라야 긴 얘기 해줘")
    assert wait_until(lambda: win.bridge.busy and voice.state.value == "말하는 중", 5)
    assert not listener.paused()                        # 대답 중에도 듣는다 (호출어만)
    listener.say(voice, "오늘 날씨 좋다")                 # 호출어 없는 말은 끼어들지 않음
    QApplication.processEvents()
    assert win.bridge.busy
    listener.say(voice, "고라야 볼륨 20으로 해줘")         # 끼어들기 → 끊고 새 명령
    assert wait_until(lambda: [t for t, _ in voice.replies][-1:] == ["볼륨 20으로 해줘"], 5)
    assert wait_until(lambda: voice.state.value == "말하는 중", 5)
    listener.say(voice, "고라야 그만")                     # 끊기만, 새 대답 없음
    assert wait_until(lambda: not win.bridge.busy, 5)
    QApplication.processEvents()
    assert len(voice.replies) == 2

    # F9: 대답 중에 누르면 끊고, 끝나는 즉시 녹음 시작
    win.voice.process = lambda clip, **kw: type("T", (), {"reply": None, "error": None, "timings": {}})()
    win._wake_mute_until = 0                              # 대답 직후 0.4초 쉬는 시간은 넘긴 것으로
    listener.say(voice, "고라야 또 긴 얘기")
    assert wait_until(lambda: win.bridge.busy, 5)
    win.start_recording()
    assert wait_until(lambda: win.recording, 5) and voice.recording
    win.stop_recording()
    assert wait_until(lambda: not win.bridge.busy, 5)
    win.settings.wake.setChecked(False)


# ------------------------------------------------------------------ 화면 개편 2차 (창·트레이·파형)

def test_frameless_window_and_buttons(make):
    win, a, _ = make(FakeLLM())
    assert win.frameless and win.windowFlags() & Qt.WindowType.FramelessWindowHint      # 기본 켜짐
    assert win.header.win_buttons.isVisible() and win.bg.resizable
    win.header.win_buttons.maximize.emit()
    assert wait_until(lambda: win.isMaximized(), 3)
    assert win.header.win_buttons.buttons["maximize"].toolTip() == "이전 크기로"
    win.header.win_buttons.maximize.emit()
    assert wait_until(lambda: not win.isMaximized(), 3)
    win.settings.frameless.setChecked(False)              # 설정에서 끄면 일반 창, 저장
    assert not (win.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert win.isVisible() and not win.header.win_buttons.isVisible() and not win.bg.resizable
    assert a.settings.get("frameless") is False


def test_close_hides_to_tray_and_quit_really_closes(make, caplog):
    import logging
    caplog.set_level(logging.INFO)
    win, a, _ = make(FakeLLM())

    class StubTray:
        def __init__(self):
            self.visible, self.messages = True, []
        def isVisible(self):
            return self.visible
        def hide(self):
            self.visible = False
        def showMessage(self, *a):
            self.messages.append(a[0])
    tray = win.tray = StubTray()
    win.close()                                           # ✕ → 숨기기 (끄지 않음)
    assert not win.isVisible() and tray.visible and len(tray.messages) == 1
    win.show_from_tray()
    assert win.isVisible()
    win.close()
    assert len(tray.messages) == 1                        # 안내는 한 번만
    win.settings.close_to_tray.setChecked(False)
    assert a.settings.get("close_to_tray") is False
    win.show_from_tray()
    exits = lambda: [r for r in caplog.records if r.getMessage().startswith("고라 종료: 정상")]  # noqa: E731
    assert exits() == []                                  # 트레이로 숨길 때는 종료 기록 없음
    win.close()                                           # 끄면 정말 닫힘
    assert not tray.visible
    assert len(exits()) == 1                              # 실사용 점검: 시작 기록과 짝 (tests/usage_check.py)


def test_approval_shows_window_hidden_in_tray(make):
    win, a, calls = make(FakeLLM(script=tool_script()))
    win.hide()
    win.send_text("복사해 줘")
    dlg = wait_dialog(win)
    assert win.isVisible()
    dlg.reject()
    assert wait_until(lambda: not win.bridge.busy, 5)


def test_core_level_mapping_and_waveform_feed(make):
    from gui.main_window import core_level
    assert core_level(0.0) == 0.0 and core_level(0.003) == 0.0       # -50dB 잡음은 0
    assert 0.4 < core_level(0.05) < 0.7 and core_level(1.0) == 1.0
    holder = {}
    win, a, _ = make(FakeLLM(), voice_factory=lambda: WakeFakeVoice(None))
    voice = win.voice
    voice.player = type("P", (), {"level": staticmethod(lambda: 0.3)})()
    voice.state = type("S", (), {"value": "말하는 중"})()
    win._feed_core_level()
    core = win.character.core
    assert core._target > 0.8
    for _ in range(10):
        core._tick()
    assert core.level > 0.5
    voice.state = type("S", (), {"value": "대기"})()
    win._feed_core_level()
    assert core._target == 0.0
    core.grab()                                            # 파형 그리기 오류 없음


def test_timer_fired_shows_in_chat_and_speaks(make):
    """다른 스레드에서 타이머가 울려도 메인 스레드에서 대화창·상태 줄에 보이고, 음성이 있으면 말한다."""
    import threading
    from datetime import datetime, timedelta

    spoken = []
    voice = WakeFakeVoice(None)
    voice.acknowledge = lambda text="네?": spoken.append(text)
    win, a, _ = make(FakeLLM(), voice_factory=lambda: voice)
    voice.assistant = a
    t = a.timers.add("타이머", "라면", datetime.now() + timedelta(minutes=3))
    threading.Thread(target=a.timers.fire, args=(t.id,)).start()
    assert wait_until(lambda: "⏰ 라면 시간이에요!" in win.chat.view.texts())
    assert wait_until(lambda: spoken == ["라면 시간이에요!"])
    assert "라면" in win.statusBar().currentMessage()


def test_approval_dialog_long_text_in_scroll_box(qapp):
    """'한 줄\\n\\n본문' 요약은 본문을 스크롤 상자로 보여 준다 (화면 글자 보내기 전 확인)."""
    from gui.approval_dialog import ApprovalDialog
    from gui.bridge import PendingApproval
    from security.permission_manager import ApprovalRequest
    body = "\n".join(f"{i}번째 줄 [이메일]" for i in range(60))
    dlg = ApprovalDialog(PendingApproval(ApprovalRequest("read_screen_text", RiskLevel.MEDIUM,
                                                         "화면에서 읽은 글을 보낼까요?\n\n" + body, 30)))
    assert dlg.summary.text() == "화면에서 읽은 글을 보낼까요?"
    assert dlg.detail is not None and dlg.detail.toPlainText() == body and dlg.detail.maximumHeight() <= 260
    short = ApprovalDialog(PendingApproval(ApprovalRequest("copy_file", RiskLevel.MEDIUM, "파일 a를 b로 복사", 30)))
    assert short.detail is None and short.summary.text() == "파일 a를 b로 복사"
    for d in (dlg, short):
        d.reject()


def test_second_launch_shows_existing_window(qapp):
    """두 번째 실행은 'show'만 보내고 끝난다 → 첫 실행이 창을 보여 준다."""
    from gui.single_instance import InstanceServer, notify_running, server_name
    name = server_name("pytest-" + str(os.getpid()))
    assert not notify_running(name, 200)              # 아직 아무도 없음
    shown = []
    srv = InstanceServer(lambda: shown.append(1), name)
    import subprocess
    import sys
    # 실제처럼 다른 프로세스가 알린다 (같은 스레드에서는 서버가 받을 틈이 없음)
    child = subprocess.Popen([sys.executable, "-c",
                              "import sys; from PySide6.QtCore import QCoreApplication; a = QCoreApplication([]); "
                              "from gui.single_instance import notify_running; "
                              f"sys.exit(0 if notify_running({name!r}, 3000) else 3)"])
    deadline = time.time() + 10
    while child.poll() is None and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert child.returncode == 0
    deadline = time.time() + 3
    while not shown and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert shown == [1]
    srv.server.close()
    assert server_name("Kim") == server_name("kim") != server_name("lee")


def test_assistant_links_are_clickable_and_short(qapp):
    """12-15 실사용: 말풍선이 글자만 보여서 200자 기사 주소를 복사하다 400 오류 → 누르는 링크로."""
    import html
    from PySide6.QtWidgets import QLabel
    from gui.chat_widget import Bubble, link_display
    url = "https://news.google.com/rss/articles/CBMiAAA_bb-c?oc=5"
    raw = f"1. 응원봉 전시 (연합뉴스)\n   링크: [{url}]({url})\n2. 원문: {url}.\n<b>굵게</b> 아님"
    b = Bubble(raw, "assistant")
    assert b.text() == raw                                    # 원래 글은 그대로 (저장·이어 붙이기)
    assert b.textFormat() == Qt.TextFormat.RichText and b.openExternalLinks()
    shown = QLabel.text(b)
    assert shown.count(f'href="{html.escape(url, quote=True)}"') == 2 and "🔗 열기 (news.google.com)" in shown
    assert "&lt;b&gt;굵게&lt;/b&gt;" in shown                 # 다른 글은 HTML로 해석하지 않음
    assert url not in link_display(raw)[1]                    # 너비 계산은 짧은 이름으로
    assert link_display("javascript:alert(1) 그냥 글") is None
    b.append(" 더")                                            # 스트리밍 이어 붙이기
    assert b.text() == raw + " 더"
    plain = Bubble("링크 없는 답", "assistant")
    assert plain.textFormat() == Qt.TextFormat.PlainText
    user = Bubble(f"이거 열어 {url}", "user")                  # 사용자 말풍선은 글자 그대로
    assert user.textFormat() == Qt.TextFormat.PlainText


def test_chat_keeps_scroll_when_user_reads_above(qapp):
    """12-15 사용자 요청: 위로 올려 읽는 중에는 답이 와도 맨 아래로 끌려 내려가지 않게."""
    from gui.chat_widget import ChatView
    def settle():
        for _ in range(5):
            qapp.processEvents()
            QTest.qWait(10)
    v = ChatView()
    v.resize(500, 300)
    v.show()
    bar = v.verticalScrollBar()
    for i in range(30):
        v.add(f"답 {i} " + "긴 글 " * 30, "assistant")
    settle()
    assert bar.maximum() > 0 and bar.value() == bar.maximum()        # 처음엔 따라 내려감
    bar.setValue(0)                                                   # 사용자가 위로 올림
    settle()
    b = v.add("스트리밍 중인 답", "assistant")
    for _ in range(20):
        b.append(" 이어지는 글" * 10)
        settle()
    assert bar.value() == 0                                           # 그 자리 그대로
    bar.setValue(bar.maximum())                                       # 다시 맨 아래로 내리면
    settle()
    v.add("새 답 " * 40, "assistant")
    settle()
    assert bar.value() == bar.maximum()                               # 다시 따라감
    bar.setValue(0)
    settle()
    v.add("내가 한 말", "user")                                        # 내가 말하면 최신으로
    settle()
    assert bar.value() == bar.maximum()
    v.close()
