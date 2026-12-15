"""메인 창 (spec §7, FR-60~65).

HUD 화면 (화면정의서 v0.3): 위 헤더(시계·시스템 계기) / 왼쪽 대화 기록 / 가운데 탭(대화·작업 이력·기억·설정)
/ 오른쪽 고라 코어(상태·한마디·엔진 정보) / 아래 상태 표시줄.
메인 스레드는 화면만 다루고, 대화·음성·모델 조회는 모두 Bridge 워커에서 실행한다.
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from PySide6.QtCore import QByteArray, QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (QApplication, QMenu, QSystemTrayIcon, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from gui.approval_dialog import ApprovalDialog
from gui.bridge import Bridge, PendingApproval
from gui import theme as T
from gui.character import NAME, CharacterPanel, app_icon
from gui.chat_widget import ChatWidget
from gui.hud import HudBackground, HudHeader, HudPanel, Readout
from gui.memory_widget import MemoryWidget
from gui.settings_widget import SettingsWidget
from gui.task_widget import TaskWidget
from gui.voice_widget import VoiceWidget
from llm.errors import AssistantError
from llm.ollama_client import ChatResult
from memory.conversation import describe_tool_record

log = logging.getLogger(__name__)

# Tool 결과 → (표정, 고라의 말)
TOOL_MOOD = {"success": ("cheer", "해냈어요!"), "unverified": ("curious", "했는데, 잘 됐는지 확인해 주세요."),
             "denied": ("sad", "알겠어요, 안 할게요."), "cancelled": ("neutral", "그만둘게요."),
             "timeout": ("surprised", "시간이 너무 오래 걸렸어요!")}

TOOL_ICON = {"success": "✓", "unverified": "≈", "failed": "✗", "error": "✗", "timeout": "⏱",
             "unknown_tool": "⛔", "invalid_args": "⛔", "denied": "🚫", "cancelled": "–"}


class MainWindow(QMainWindow):
    def __init__(self, cfg, assistant, *, bridge: Bridge, voice_factory: Callable[[], object] | None = None,
                 safety_info: dict | None = None, preload_voice: bool = True) -> None:
        super().__init__()
        self._opened_at = time.monotonic()
        self.cfg = cfg
        self.assistant = assistant
        self.bridge = bridge
        self._voice_factory = voice_factory
        self.voice = None
        # 저장된 설정 복원 (FR-50). 모델은 build_assistant에서 이미 복원됨
        self.saved = assistant.settings.load() if getattr(assistant, "settings", None) is not None else {}
        self.tts_for_text = bool(self.saved.get("tts_for_text", getattr(cfg, "tts_for_text", False)))
        self.tts_voice = self.saved.get("tts_voice", getattr(cfg, "tts_voice", "F1"))
        self.recording = False
        # 호출어 대기 모드 ("고라야")
        self.wake_on = bool(self.saved.get("wake_word", False))
        self.wake_listener = None
        self._wake_factory = None          # 테스트에서 가짜 WakeListener를 넣는다
        self._voice_ready = False
        self._acking = False
        self._wake_turn = False
        self._follow_until = 0.0           # 이 시각까지는 호출어 없이도 받음 (대답 직후)
        self._wake_mute_until = 0.0        # 고라 목소리 끝자락을 듣지 않도록 잠깐 쉼
        # 대답 중 끼어들기: '고라야 …'로 불리면 지금 대답을 끊고 이어서 처리, F9는 끊고 바로 녹음
        self._pending_hit = None
        # 창 (화면 개편 2차): 테두리 없는 HUD 창, ✕ → 트레이로 숨기기. 둘 다 기본 켜짐, 설정 탭에서 끔
        self.frameless = bool(self.saved.get("frameless", True))
        self.close_to_tray = bool(self.saved.get("close_to_tray", True))
        self.tray: QSystemTrayIcon | None = None
        self._quitting = False
        self._tray_hint_shown = False
        self._ptt_held = False
        self._record_after_cancel = False
        self._pending_dialogs: list[ApprovalDialog] = []
        self.setWindowTitle(f"{NAME} · AI 음성 비서")
        self.setWindowIcon(app_icon())
        T.apply(QApplication.instance())
        self.resize(1320, 820)

        # ---- 위젯
        self.history = QListWidget()
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history.setTextElideMode(Qt.TextElideMode.ElideRight)  # 긴 제목은 … 로
        self.new_btn = QPushButton("+ 새 대화")
        self.del_btn = QPushButton("삭제")
        self.del_btn.setObjectName("danger")
        side = HudPanel("대화 기록", "LOG")
        side.setObjectName("side")
        side.shrinkable = True
        side.body().addWidget(self.history, 1)
        row = QHBoxLayout()
        row.addWidget(self.new_btn)
        row.addWidget(self.del_btn)
        side.body().addLayout(row)

        self.chat = ChatWidget()
        self.voice_w = VoiceWidget()
        self.character = CharacterPanel()
        chat_page = QWidget()
        page = QVBoxLayout(chat_page)
        page.setContentsMargins(8, 8, 8, 8)
        page.addWidget(self.chat, 1)
        page.addWidget(self.voice_w)
        self.tasks = TaskWidget()
        self.memories = MemoryWidget()
        self.settings = SettingsWidget()
        self.tabs = QTabWidget()
        self.tabs.addTab(chat_page, "01  대화")
        self.tabs.addTab(self.tasks, "02  작업 이력")
        self.tabs.addTab(self.memories, "03  기억")
        self.tabs.addTab(self.settings, "04  설정")
        if getattr(assistant, "memory", None) is None:
            self.memories.setEnabled(False)
            self.memories.notice.setText("기억 기능이 꺼져 있어요.")

        # 오른쪽: 고라 코어 + 엔진 정보 (어느 탭에서도 보임)
        self.readout = Readout([("model", "MODEL"), ("stt", "STT"), ("tts", "TTS"), ("mic", "MIC"),
                                ("level", "권한")])
        self.current_task = QLabel("현재 작업 없음")
        self.current_task.setWordWrap(True)
        self.current_task.setProperty("muted", True)
        self.current_task.setFont(T.font("hud", 11, spacing=1))
        core = HudPanel("고라 코어", "CORE")
        self.side_panel, self.core_panel = side, core
        core.shrinkable = True
        core.setMaximumWidth(320)
        core.body().addWidget(self.character)
        core.body().addSpacing(6)
        sys_title = QLabel("SYSTEM")
        sys_title.setFont(T.font("hud", 11, bold=True, spacing=3))
        sys_title.setStyleSheet(f"color:{T.CYAN};")
        core.body().addWidget(sys_title)
        core.body().addWidget(self.readout)
        core.body().addWidget(self.current_task)
        core.body().addStretch(1)

        split = QSplitter()
        split.setHandleWidth(10)
        split.addWidget(side)
        split.addWidget(self.tabs)
        split.addWidget(core)
        split.setStretchFactor(1, 1)
        split.setCollapsible(1, False)
        split.setSizes([230, 780, 300])

        self.header = HudHeader()
        bg = HudBackground()
        self.bg = bg
        root = QVBoxLayout(bg)
        self.root_layout = root
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.header)
        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 10)
        body.addWidget(split)
        root.addLayout(body, 1)
        self.setCentralWidget(bg)

        self.ai_state = QLabel("대기")
        self.voice_info = QLabel("")
        self.statusBar().addWidget(self.ai_state, 1)
        self.statusBar().addPermanentWidget(self.voice_info)

        # ---- 연결
        b = self.bridge
        b.token.connect(self.chat.append_token)
        b.turn_finished.connect(self._on_turn_finished)
        b.tool_outcome.connect(self._on_tool)
        b.transcript.connect(self._on_transcript)
        b.voice_state.connect(self._on_voice_state)
        b.approval_requested.connect(self._on_approval)
        b.job_done.connect(self._on_job)
        b.wake_hit.connect(self._on_wake_hit)
        b.wake_silent.connect(self._on_wake_silent)
        self.assistant.tool_listeners.append(b.tool_outcome.emit)  # 음성 턴의 Tool 결과도 받음
        b.timer_fired.connect(self._on_timer_fired)
        if getattr(self.assistant, "timers", None) is not None:
            self.assistant.timers.listeners.append(b.timer_fired.emit)

        self.chat.send_requested.connect(self.send_text)
        self.chat.cancel_requested.connect(self.cancel)
        self.voice_w.ptt_pressed.connect(self.start_recording)
        self.voice_w.ptt_released.connect(self.stop_recording)
        self.new_btn.clicked.connect(self.new_conversation)
        self.del_btn.clicked.connect(self.delete_conversation)
        self.history.itemClicked.connect(self._open_item)
        self.tasks.refresh_btn.clicked.connect(self.refresh_tasks)
        self.settings.apply_requested.connect(self.apply_settings)
        self.settings.refresh_models.connect(self.load_models)
        self.settings.tool_changed.connect(self.change_tool)
        self.settings.mic_selected.connect(self.change_mic)
        self.settings.mic_test_requested.connect(self.test_mic)
        self.settings.wake_toggled.connect(self.toggle_wake)
        self.settings.window_option.connect(self.change_window_option)
        hb = self.header.win_buttons
        hb.minimize.connect(self.showMinimized)
        hb.maximize.connect(self.toggle_maximized)
        hb.close.connect(self.close)
        self._core_timer = QTimer(self)          # 코어 파형: 지금 소리 크기 (말하기·녹음·듣기)
        self._core_timer.timeout.connect(self._feed_core_level)
        self._core_timer.start(50)
        self._wake_ui_timer = QTimer(self)
        self._wake_ui_timer.timeout.connect(self._update_wake_label)
        self._mic_testing = False
        self._level_timer = QTimer(self)        # 녹음 중 입력 크기 막대
        self._level_timer.timeout.connect(self._show_level)
        self.memories.add_requested.connect(self.add_memory)
        self.memories.edit_requested.connect(self.edit_memory)
        self.memories.delete_requested.connect(self.delete_memory)

        # ---- 초기 상태
        self.settings.set_values(voice=self.tts_voice, tts_for_text=self.tts_for_text)
        self.settings.set_wake(self.wake_on)
        self.settings.set_window_options(frameless=self.frameless, close_to_tray=self.close_to_tray)
        self.apply_frameless(self.frameless)
        self._init_tray()
        geometry = self.saved.get("window_geometry")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        self.settings.set_models([], assistant.client.model)
        self.readout.set("model", assistant.client.model)
        self.readout.set("stt", "준비 전")
        self.readout.set("tts", "준비 전")
        if safety_info:
            self.readout.set("level", str(safety_info.get("level", "-")).split(" —")[0])
            self.settings.set_safety(safety_info.get("level", "-"), safety_info.get("roots", []),
                                     safety_info.get("apps", []))
        self.refresh_history()
        self.refresh_tasks()
        self.refresh_memories()
        self.refresh_tools()
        self.load_models()
        self._init_voice(preload_voice)
        self.chat.view.add(f"안녕하세요, 저는 {NAME}예요! 글로 써도 되고, 🎙 버튼(또는 F9)을 누른 채 말해도 돼요."
                           + (" '고라야'라고 불러도 돼요." if self.wake_on else ""), "info")
        self.chat.focus_input()

    # ------------------------------------------------------------------ 상태

    def set_ai_state(self, text: str) -> None:
        self.ai_state.setText(text)
        self.character.set_state(text.rstrip("…"))

    def set_current_task(self, text: str | None) -> None:
        self.tasks.set_current(text)
        self.current_task.setText(f"▸ {text}" if text else "현재 작업 없음")

    def _set_busy(self, busy: bool) -> None:
        self.chat.set_busy(busy)
        self.history.setEnabled(not busy)
        self.new_btn.setEnabled(not busy)
        self.del_btn.setEnabled(not busy)

    # ------------------------------------------------------------------ 텍스트

    def send_text(self, text: str) -> None:
        if self.bridge.busy:
            return
        self.character.wake()
        self.chat.view.add(text, "user")
        self.chat.begin_reply()
        self._set_busy(True)
        self.set_ai_state("생각 중…")
        b = self.bridge
        if self.tts_for_text and self.voice is not None:
            started = b.run_turn(lambda c: self.voice.speak_reply(text, on_token=b.token.emit, cancel=c))
        else:
            started = b.run_turn(lambda c: self.assistant.send_text(text, on_token=b.token.emit, cancel=c))
        if not started:
            self._set_busy(False)

    def cancel(self) -> None:
        self.bridge.request_cancel()
        if self.voice is not None:
            self.voice.stop_speaking()
        self.set_ai_state("중단하는 중…")

    def _on_tool(self, out) -> None:
        self.chat.view.add(f"{TOOL_ICON.get(out.outcome.value, '?')} [{out.tool_name}] {out.message}", "tool")
        self.set_current_task(f"{out.tool_name} — {out.message}")
        mood = TOOL_MOOD.get(out.outcome.value, ("sad", "앗, 잘 안 됐어요."))
        self.character.flash(*mood)

    def _on_turn_finished(self, result, err) -> None:
        self._set_busy(False)
        now = time.monotonic()
        self._wake_mute_until = now + 0.4
        if self._wake_turn:
            self._wake_turn = False
            self._follow_until = now + self.FOLLOW_UP_S
            self._update_wake_label()
        self.set_current_task(None)
        if err is not None:
            self.chat.end_reply()
            self._show_error(err)
        else:
            reply, turn_error = self._unpack(result)
            if reply is None:
                self.chat.end_reply(cancelled=True)
            else:
                self.chat.end_reply(reply.text, cancelled=reply.cancelled)
            if turn_error is not None:
                self._show_error(turn_error)
            used = self.assistant.last_used_memories if hasattr(self.assistant, "last_used_memories") else []
            if used:
                self.chat.view.add(f"📌 기억 {len(used)}개 참고: " + " / ".join(m.content for m in used), "info")
            timings = getattr(result, "timings", None)
            if timings and "stt_ms" in timings:      # 실사용 점검용, 숫자만 (tests/usage_check.py)
                first = f"{timings['first_audio_ms'] / 1000:.2f}s" if "first_audio_ms" in timings else "-"
                log.info("음성 턴: 인식 %.2fs, 첫 소리 %s", timings["stt_ms"] / 1000, first)
            if timings and "first_audio_ms" in timings:
                self.chat.view.add(f"인식 {timings.get('stt_ms', 0) / 1000:.1f}s · 첫 소리 "
                                   f"{timings['first_audio_ms'] / 1000:.1f}s", "info")
        ch = self.character
        recent = (ch.mood, ch.says.text()) if ch._flash_timer.isActive() else None  # 방금 Tool 결과 표정
        self.set_ai_state("대기")
        if err is not None or self._unpack(result)[1] is not None:
            ch.flash("sad", "앗, 문제가 생겼어요.", 4000)
        elif recent:
            ch.flash(*recent, 2500)
        self.refresh_history()
        self.refresh_tasks()
        self.refresh_memories()   # 대화 중 '기억해'로 저장됐을 수 있음
        self.chat.focus_input()
        # 끼어들기로 끊긴 턴이면 이어서 처리
        if self._record_after_cancel:
            self._record_after_cancel = False
            if self._ptt_held:
                self.start_recording()
        elif self._pending_hit is not None:
            hit, self._pending_hit = self._pending_hit, None
            QTimer.singleShot(0, lambda: self._on_wake_hit(hit))

    @staticmethod
    def _unpack(result):
        if isinstance(result, ChatResult):
            return result, None
        return getattr(result, "reply", None), getattr(result, "error", None)  # VoiceTurn

    def _show_error(self, err) -> None:
        if isinstance(err, AssistantError):
            msg = err.user_message
        elif isinstance(err, RuntimeError):
            msg = str(err)
        else:
            msg = f"예기치 못한 오류가 발생했어요 ({type(err).__name__}). 로그를 확인해 주세요."
        self.chat.view.add("⚠ " + msg, "error")
        self.statusBar().showMessage(msg, 8000)

    # ------------------------------------------------------------------ 음성

    def _init_voice(self, preload: bool) -> None:
        if self._voice_factory is None:
            self.voice_w.set_available(False, "음성 기능이 꺼져 있어요 (VOICE_ENABLED)")
            return
        try:
            self.voice = self._voice_factory()
        except AssistantError as e:
            self.voice_w.set_available(False, e.user_message)
            return
        self.voice.on_state = lambda s: self.bridge.voice_state.emit(s.value)
        if self.tts_voice != getattr(self.cfg, "tts_voice", "F1"):
            _set_tts_voice(self.voice.tts, self.tts_voice)  # 저장된 음색 (모델 로딩 전이라 이름만 바꿈)
        if preload:
            self.voice_w.set_state("준비 중")
            self.character.set_state("준비 중")
            self.voice_info.setText("음성 모델 준비 중…")
            self.bridge.run_job("preload", self.voice.preload)
        else:
            self.voice_w.set_state("대기")

    def start_recording(self) -> None:
        self._ptt_held = True
        if self.voice is None or self.recording or self._mic_testing:
            return
        if self.bridge.busy:
            # 대답 중에 F9 → 지금 대답을 끊고, 끝나는 즉시 녹음 시작 (계속 누르고 있으면)
            self._record_after_cancel = True
            self._pending_hit = None
            self.cancel()
            return
        self.character.wake()
        try:
            self.voice.start_recording()
        except AssistantError as e:
            self._show_error(e)
            return
        except RuntimeError as e:
            self.statusBar().showMessage(str(e), 4000)
            return
        self.recording = True
        self._level_timer.start(60)

    def _show_level(self) -> None:
        if self.voice is not None and self.recording:
            self.voice_w.set_level(getattr(self.voice.recorder, "level", 0.0))

    def stop_recording(self) -> None:
        self._ptt_held = False
        if not self.recording:
            self._record_after_cancel = False
            return
        self.recording = False
        self._level_timer.stop()
        clip = self.voice.stop_recording()
        if clip.duration_s < 0.3:
            self.statusBar().showMessage("너무 짧아요. 버튼을 누른 채로 말씀해 주세요.", 4000)
            self.voice_w.set_state("대기")
            return
        self._set_busy(True)
        b = self.bridge
        self._voice_reply_started = False
        b.run_turn(lambda c: self.voice.process(clip, on_token=b.token.emit,
                                                on_transcript=lambda tr: b.transcript.emit(tr.text), cancel=c))

    def _on_transcript(self, text: str) -> None:
        self.chat.view.add("🎙 " + text, "user")
        self.chat.begin_reply()

    def _on_voice_state(self, state: str) -> None:
        self.voice_w.set_state(state)
        if state != "대기":
            self.set_ai_state(state)
        elif not self.bridge.busy:
            self.character.set_state("대기")

    # ------------------------------------------------------------------ 호출어 ("고라야")

    FOLLOW_UP_S = 8.0

    def toggle_wake(self, on: bool) -> None:
        self.wake_on = on
        if self.tray is not None:
            self._tray_wake.blockSignals(True)
            self._tray_wake.setChecked(on)
            self._tray_wake.blockSignals(False)
        self.saved["wake_word"] = on
        self._save_settings({"wake_word": on})
        if not on:
            self.stop_wake()
            self.settings.show_mic_result("'고라야' 부르기를 껐어요. 마이크를 더 이상 듣지 않아요.", "ok")
        elif self._voice_ready:
            if self.start_wake():
                self.settings.show_mic_result("'고라야' 하고 불러 보세요. (예: 고라야, 볼륨 20으로 해 줘)", "ok")
        else:
            self.settings.show_mic_result("음성 준비가 끝나면 '고라야' 대기를 시작해요.", "warn")

    def start_wake(self) -> bool:
        if self.voice is None or self.wake_listener is not None:
            return self.wake_listener is not None
        from voice.wake import WakeListener
        factory = self._wake_factory or WakeListener
        try:
            listener = factory(self._wake_heard, device=getattr(self.voice.recorder, "device", None),
                               paused=self._wake_paused, on_silent=self.bridge.wake_silent.emit)
            listener.start()
        except AssistantError as e:
            self._show_error(e)
            self.wake_on = False
            self.settings.set_wake(False)
            return False
        self.wake_listener = listener
        self._wake_ui_timer.start(250)
        self._update_wake_label()
        return True

    def stop_wake(self) -> None:
        listener, self.wake_listener = self.wake_listener, None
        if listener is not None:
            listener.stop()
        self._wake_ui_timer.stop()
        self._follow_until = 0.0
        self.voice_w.set_wake("")

    def _wake_paused(self) -> bool:
        """듣기 스레드에서 부른다. F9 녹음·마이크 테스트·'네?' 대답 중이면 듣지 않는다.

        고라가 처리·말하는 중에는 듣되, 호출어로 시작하는 말만 받는다 (끼어들기, _wake_heard).
        """
        # 말 끝난 뒤 잠깐 쉬기는 호출어 없이 받는 이어 말하기용. 처리 중 끼어들기는 호출어가 필수라 쉬지 않는다
        return (self.recording or self._mic_testing or self._acking
                or (time.monotonic() < self._wake_mute_until and not self._wake_busy()))

    def _wake_busy(self) -> bool:
        state = getattr(getattr(self.voice, "state", None), "value", "대기")
        return self.bridge.busy or state != "대기"

    def _wake_heard(self, clip) -> None:
        """듣기 스레드: 잘라 온 말을 인식해서 호출어면 메인 스레드로 알린다."""
        if self.voice is None or self._wake_paused():
            return
        barge = self._wake_busy()
        hit = self.voice.hear(clip, follow_up=not barge and time.monotonic() < self._follow_until,
                              barge_in=barge)
        if hit is not None:
            try:
                self.bridge.wake_hit.emit(hit)
            except RuntimeError:     # 창이 닫히는 중
                pass

    def _on_wake_hit(self, hit) -> None:
        from voice.wake import is_stop
        if self.voice is None or self.recording or self._acking:
            return
        if self.bridge.busy:
            # 대답 중에 불림 → 지금 대답을 끊고, 끝나면 새 명령 처리 ('그만'이면 끊기만)
            self._pending_hit = None if is_stop(hit.command) else hit
            self._record_after_cancel = False
            self.cancel()
            return
        if is_stop(hit.command):
            self.voice.stop_speaking()
            return
        self._follow_until = 0.0
        self.character.wake()
        if not hit.command:
            self._acking = True
            self.ai_state.setText("부름 받음")
            self.character.set_state("녹음 중", "네? 말씀하세요.")
            self.bridge.run_job("wake_ack", self.voice.acknowledge)
            return
        cmd = hit.command
        self.chat.view.add("🎙 " + cmd, "user")
        self.chat.begin_reply()
        self._set_busy(True)
        self.set_ai_state("생각 중…")
        b = self.bridge
        self._wake_turn = True
        if not b.run_turn(lambda c: self.voice.speak_reply(cmd, on_token=b.token.emit, cancel=c, mode="voice")):
            self._wake_turn = False
            self._set_busy(False)

    def _on_wake_silent(self) -> None:
        mic = self.settings.mic_label.text()
        msg = (f"'고라야' 대기 중인데 마이크({mic})에서 소리가 전혀 들어오지 않아요. "
               "설정 탭에서 다른 마이크를 골라 주세요.")
        self.chat.view.add("⚠ " + msg, "error")
        self.statusBar().showMessage(msg, 8000)

    def _update_wake_label(self) -> None:
        if self.wake_listener is None:
            self.voice_w.set_wake("")
        else:
            self.voice_w.set_wake("follow" if time.monotonic() < self._follow_until else "listen")

    # ------------------------------------------------------------------ 승인

    def _on_approval(self, pending: PendingApproval) -> None:
        if not self.isVisible():
            self.show_from_tray()      # 트레이에 숨어 있어도 승인 창은 꼭 보이게
        dlg = ApprovalDialog(pending, self)
        self._pending_dialogs.append(dlg)
        dlg.finished.connect(lambda _r: self._pending_dialogs.remove(dlg) if dlg in self._pending_dialogs else None)
        self.set_current_task(f"승인 대기: {pending.request.summary}")
        self.character.set_state("승인 대기", "이거 해도 될까요? 확인해 주세요.")
        dlg.open()

    # ------------------------------------------------------------------ 백그라운드 작업 결과

    def load_models(self) -> None:
        self.bridge.run_job("models", self.assistant.client.list_models)

    def _on_job(self, tag: str, result, err) -> None:
        if tag == "models":
            if err is None:
                self.settings.set_models(result, self.assistant.client.model)
            else:
                self._show_error(err)
        elif tag == "preload":
            if err is not None:
                self.voice_w.set_available(False, str(err))
                self.voice_info.setText("음성 준비 실패")
                self.readout.set("stt", "실패")
                self.character.set_state("사용 불가")
                return
            info = result or {}
            stt, tts = info.get("stt", "?"), info.get("tts", "?")
            ok = not str(stt).startswith("실패")
            self.voice_w.set_available(ok, str(stt))
            self._voice_ready = ok
            if ok and self.wake_on:
                self.start_wake()
            if ok:
                self.voice_w.set_state("대기")
                if not self.bridge.busy:
                    self.character.set_state("대기", "준비 완료! 무엇을 도와드릴까요?")
            self.voice_info.setText(f"인식 {stt} · 합성 {tts}")
            self.readout.set("stt", str(stt))
            self.readout.set("tts", str(tts))
            self.settings.stt_label.setText(str(stt))
            try:
                self.settings.mic_label.setText(self.voice.recorder.check_device())
            except AssistantError as e:
                self.settings.mic_label.setText(e.user_message)
            self.voice_w.set_devices(self.settings.mic_label.text())
            self.readout.set("mic", self.settings.mic_label.text())
            self.refresh_mics()
        elif tag == "mic_test":
            self._mic_testing = False
            self.settings.mic_test_btn.setEnabled(True)
            if err is not None:
                msg = err.user_message if isinstance(err, AssistantError) else str(err)
                self.settings.show_mic_result(msg, "bad")
            else:
                self.settings.show_mic_result(*mic_verdict(*result))
        elif tag == "voice_change" and err is not None:
            self._show_error(err)
        elif tag == "wake_ack":
            self._acking = False
            now = time.monotonic()
            self._wake_mute_until = now + 0.4
            self._follow_until = now + self.FOLLOW_UP_S
            self._update_wake_label()
            if not self.bridge.busy:
                self.character.set_state("대기")

    # ------------------------------------------------------------------ 마이크 (고르기·테스트)

    def refresh_mics(self) -> None:
        from voice.microphone import Recorder, list_input_devices
        saved = self.saved.get("mic_device")
        current = saved if saved is not None else (getattr(self.cfg, "mic_device", "") or "")
        recorder = getattr(self.voice, "recorder", None)
        # 실제 Recorder일 때만 오디오 장치를 조회한다 (가짜 음성 엔진을 쓰는 테스트에서는 하드웨어를 건드리지 않음)
        names = list_input_devices() if isinstance(recorder, Recorder) else getattr(recorder, "device_names", [])
        self.settings.set_mics(names, current)

    def change_mic(self, name: str) -> None:
        if self.voice is None:
            return
        if self.recording or self.bridge.busy or self._mic_testing:
            self.settings.show_mic_result("지금은 바꿀 수 없어요. 처리가 끝난 뒤 다시 골라 주세요.", "warn")
            return
        try:
            self.voice.recorder.set_device(name or None)
            label = self.voice.recorder.check_device()
        except AssistantError as e:
            self.settings.show_mic_result(e.user_message, "bad")
            return
        self.saved["mic_device"] = name
        self._save_settings({"mic_device": name})
        if self.wake_listener is not None:     # 호출어 대기도 새 마이크로
            self.stop_wake()
            self.start_wake()
        self.settings.mic_label.setText(label)
        self.voice_w.set_devices(label)
        self.readout.set("mic", label)
        self.settings.show_mic_result(f"'{label}'로 바꿨어요 (저장됨). '마이크 테스트'로 확인해 보세요.", "ok")

    def test_mic(self) -> None:
        if self.voice is None or self.recording or self.bridge.busy or self._mic_testing:
            self.settings.show_mic_result("지금은 테스트할 수 없어요.", "warn")
            return
        self._mic_testing = True
        self.settings.mic_test_btn.setEnabled(False)
        self.settings.show_mic_result("녹음 중… 지금 말해 보세요 (1.5초)", "warn")
        self.bridge.run_job("mic_test", lambda: self.voice.recorder.measure(1.5))

    # ------------------------------------------------------------------ 대화 기록

    def refresh_history(self) -> None:
        self.history.clear()
        current = self.assistant.current_conversation_id
        for c in self.assistant.list_conversations():
            item = QListWidgetItem(f"{c.title}\n{c.updated_at[5:16].replace('T', ' ')} · {c.message_count}개")
            item.setData(Qt.ItemDataRole.UserRole, c.id)
            self.history.addItem(item)
            if c.id == current:
                item.setSelected(True)

    def _open_item(self, item: QListWidgetItem) -> None:
        cid = item.data(Qt.ItemDataRole.UserRole)
        try:
            messages = self.assistant.open_conversation(cid)
        except Exception as e:  # noqa: BLE001
            self._show_error(e)
            return
        self.chat.view.clear()
        for m in messages:
            if m.role == "tool":
                name, status, message = describe_tool_record(m.content)
                self.chat.view.add(f"{TOOL_ICON.get(status, '?')} [{name}] {message}", "tool")
                continue
            kind = "user" if m.role == "user" else "assistant"
            text = ("🎙 " if m.input_mode == "voice" and m.role == "user" else "") + m.content
            if m.status != "ok":
                text += f"  ({'중단됨' if m.status == 'cancelled' else '오류'})"
            self.chat.view.add(text, kind)
        self.tabs.setCurrentIndex(0)

    def new_conversation(self) -> None:
        self.assistant.new_conversation()
        self.chat.view.clear()
        self.chat.view.add("새 대화를 시작했어요.", "info")
        self.refresh_history()

    def delete_conversation(self) -> None:
        item = self.history.currentItem()
        if item is None:
            return
        cid = item.data(Qt.ItemDataRole.UserRole)
        if QMessageBox.question(self, "대화 삭제", "이 대화를 삭제할까요? 되돌릴 수 없어요.",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        was_current = cid == self.assistant.current_conversation_id
        self.assistant.delete_conversation(cid)
        if was_current:
            self.chat.view.clear()
        self.refresh_history()

    # ------------------------------------------------------------------ 작업 이력

    def refresh_tasks(self) -> None:
        agent = self.assistant.agent
        history = getattr(getattr(agent, "router", None), "history", None)
        if history is not None:
            self.tasks.show_records(history.recent(100))

    # ------------------------------------------------------------------ 기억 (FR-51, FR-52)

    def refresh_memories(self) -> None:
        mem = getattr(self.assistant, "memory", None)
        if mem is not None:
            self.memories.show_memories(mem.list())

    def _memory_notice(self, text: str, ok: bool = True) -> None:
        self.memories.notice.setStyleSheet(f"color:{T.GREEN if ok else T.RED};")
        self.memories.notice.setText(text)

    def add_memory(self, text: str) -> None:
        try:
            m = self.assistant.memory.add(text)
        except ValueError as e:
            self._memory_notice(str(e), ok=False)
            return
        self.memories.new_text.clear()
        self._memory_notice(f"기억했어요: {m.content}")
        self.character.flash("happy", "기억해 둘게요!")
        self.refresh_memories()

    def edit_memory(self, memory_id: int, old: str) -> None:
        text, ok = QInputDialog.getMultiLineText(self, "기억 수정", "내용 (300자까지)", old)
        if not ok or text.strip() == old:
            return
        try:
            self.assistant.memory.update(memory_id, text)
        except (ValueError, LookupError) as e:
            self._memory_notice(str(e) if isinstance(e, ValueError) else "이미 지워진 기억이에요.", ok=False)
        else:
            self._memory_notice("고쳤어요.")
        self.refresh_memories()

    def delete_memory(self, memory_id: int, content: str) -> None:
        if QMessageBox.question(self, "기억 삭제", f"이 기억을 지울까요? 되돌릴 수 없어요.\n\n{content}",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.assistant.memory.delete(memory_id)
        except LookupError:
            pass
        self._memory_notice("지웠어요.")
        self.refresh_memories()

    # ------------------------------------------------------------------ 설정

    def refresh_tools(self) -> None:
        if hasattr(self.assistant, "tool_restrictions"):
            self.settings.set_tools(self.assistant.tool_restrictions())

    def change_tool(self, name: str, enabled: bool, always_ask: bool) -> None:
        try:
            self.assistant.restrict_tool(name, enabled=enabled, always_ask=always_ask)
        except KeyError:
            pass
        self.refresh_tools()
        self.settings.notice.setText(f"{name}: {'사용' if enabled else '끔'}"
                                     f"{' · 항상 확인' if enabled and always_ask else ''} (저장됨)")

    def _save_settings(self, values: dict) -> None:
        store = getattr(self.assistant, "settings", None)
        if store is None:
            return
        try:
            store.update(values)
        except (KeyError, ValueError) as e:
            log.warning("설정 저장 실패: %s", e)

    def apply_settings(self, values: dict) -> None:
        model = values.get("model")
        if model and model != self.assistant.client.model:
            self.assistant.client.model = model
        self.tts_for_text = bool(values.get("tts_for_text"))
        voice = values.get("tts_voice")
        if voice:
            self.tts_voice = voice
        if voice and self.voice is not None:
            self.bridge.run_job("voice_change", lambda: _set_tts_voice(self.voice.tts, voice))
        self.readout.set("model", self.assistant.client.model)
        self._save_settings({"llm_model": self.assistant.client.model, "tts_voice": self.tts_voice,
                             "tts_for_text": self.tts_for_text})
        self.settings.notice.setText(f"적용하고 저장했어요 · 모델 {self.assistant.client.model} · 음색 {voice}"
                                     f" · 텍스트 읽기 {'켬' if self.tts_for_text else '끔'}")

    # ------------------------------------------------------------------ 종료

    # ------------------------------------------------------------------ 창 (테두리 없음·트레이)

    def apply_frameless(self, on: bool) -> None:
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, on)
        self.header.set_frameless(on)
        self.bg.resizable = on
        m = HudBackground.EDGE if on else 0      # 가장자리를 비워 두어야 끌어서 크기 조절이 됨
        self.root_layout.setContentsMargins(m, m, m, m)
        if was_visible:
            self.show()                          # 창 속성을 바꾸면 Qt가 창을 숨기므로 다시 보이기

    def toggle_maximized(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def changeEvent(self, e) -> None:  # noqa: N802
        if e.type() == QEvent.Type.WindowStateChange:
            self.header.win_buttons.set_maximized(self.isMaximized())
        super().changeEvent(e)

    def change_window_option(self, key: str, on: bool) -> None:
        self.saved[key] = on
        self._save_settings({key: on})
        if key == "frameless":
            self.frameless = on
            self.apply_frameless(on)
        elif key == "close_to_tray":
            self.close_to_tray = on
        self.settings.notice.setText(("테두리 없는 창" if key == "frameless" else "✕ → 트레이로 숨기기")
                                     + f": {'켬' if on else '끔'} (저장됨)")

    def _init_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip(f"{NAME} · AI 음성 비서")
        menu = QMenu(self)
        menu.addAction("고라 열기", self.show_from_tray)
        self._tray_wake = QAction("'고라야'로 부르기", menu)
        self._tray_wake.setCheckable(True)
        self._tray_wake.setChecked(self.wake_on)
        self._tray_wake.toggled.connect(self.settings.wake.setChecked)   # 설정 탭과 같은 경로로 저장·적용
        menu.addAction(self._tray_wake)
        menu.addSeparator()
        menu.addAction("종료", self.quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        self._tray_menu = menu
        tray.show()
        self.tray = tray

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
                self.hide()
            else:
                self.show_from_tray()

    def show_from_tray(self) -> None:
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    def _on_timer_fired(self, msg: str) -> None:
        """타이머·알람: 대화창에 표시 + 트레이 알림(창이 숨었거나 다른 창을 보는 중) + 음성이 준비됐으면 말로."""
        self.chat.view.add(msg, "tool")
        self.statusBar().showMessage(msg, 15000)
        QApplication.alert(self, 0)
        if self.tray is not None and (not self.isVisible() or not self.isActiveWindow()):
            self.tray.showMessage("고라 알림", msg, QSystemTrayIcon.MessageIcon.Information, 10000)
        if self.voice is not None and getattr(self.voice, "acknowledge", None) is not None:
            spoken = msg.lstrip("⏰ ").strip()
            self.bridge.run_job("timer_say", lambda: self.voice.acknowledge(spoken))

    def quit_app(self) -> None:
        self._quitting = True
        self.close()
        QApplication.quit()

    def _feed_core_level(self) -> None:
        """코어 파형에 지금 소리 크기를 넣는다: 말하는 중 → 스피커, F9 녹음 → 마이크, 호출어 대기 → 주변 소리(작게)."""
        if self.voice is None or not self.isVisible():
            return
        state = getattr(getattr(self.voice, "state", None), "value", "대기")
        rms, scale = 0.0, 1.0
        if self.recording:
            rms = getattr(self.voice.recorder, "level", 0.0)
        elif state == "말하는 중":
            level = getattr(getattr(self.voice, "player", None), "level", None)
            rms = level() if callable(level) else 0.0
        elif self.wake_listener is not None:
            rms, scale = getattr(self.wake_listener, "level", 0.0), 0.6
        self.character.core.set_level(core_level(float(rms)) * scale)

    # F9 누르고 있는 동안 녹음 (창이 활성일 때). 입력창·버튼은 F9를 쓰지 않아 창까지 올라온다.
    # 앱 전체 이벤트 필터는 모든 이벤트마다 Python을 거쳐, HUD 애니메이션과 겹치면 PySide가 드물게 죽었다.
    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_F9:
            if not e.isAutoRepeat():
                self.start_recording()
            e.accept()
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_F9:
            if not e.isAutoRepeat():
                self.stop_recording()
            e.accept()
            return
        super().keyReleaseEvent(e)

    # 창이 좁으면 오른쪽 코어 패널, 더 좁으면 대화 기록 패널을 숨긴다 (작은 노트북 화면)
    CORE_MIN_WIDTH = 1100
    SIDE_MIN_WIDTH = 860

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        w = self.width()
        self.core_panel.setVisible(w >= self.CORE_MIN_WIDTH)
        self.side_panel.setVisible(w >= self.SIDE_MIN_WIDTH)

    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        if self.close_to_tray and not self._quitting and self.tray is not None and self.tray.isVisible():
            # 끄지 않고 트레이로 숨김 ('고라야' 대기·작업은 계속)
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage("고라는 계속 실행 중이에요",
                                      "트레이 아이콘을 누르면 다시 열려요. 끄려면 아이콘 메뉴의 '종료'를 누르세요.",
                                      QSystemTrayIcon.MessageIcon.Information, 4000)
            return
        if self.tray is not None:
            self.tray.hide()
        if getattr(self.assistant, "timers", None) is not None:
            self.assistant.timers.shutdown()
        self._core_timer.stop()
        self._save_settings({"window_geometry": bytes(self.saveGeometry().toBase64()).decode()})
        self.stop_wake()
        self.bridge.request_cancel()
        if self.voice is not None:
            self.voice.stop_speaking()
        for d in list(self._pending_dialogs):
            d.reject()
        # 실사용 점검용: 시작 기록(app/main.py)과 짝. 이 줄이 없으면 비정상 종료 (tests/usage_check.py)
        log.info("고라 종료: 정상 (실행 %.0f분)", (time.monotonic() - self._opened_at) / 60)
        super().closeEvent(e)


def core_level(rms: float, floor_db: float = -45.0) -> float:
    """RMS → 코어 파형 크기 0~1. floor_db 이하(주변 잡음)는 0."""
    import math
    if rms <= 1e-6:
        return 0.0
    db = 20 * math.log10(rms)
    return max(0.0, min(1.0, (db - floor_db) / (-6.0 - floor_db)))


def mic_verdict(rms: float, peak: float) -> tuple[str, str]:
    """마이크 테스트 결과 → (문구, 색 종류)."""
    import math

    from voice.audio import SILENT_PEAK
    if peak < SILENT_PEAK:
        return ("✗ 소리가 전혀 들어오지 않아요. 헤드셋 마이크 음소거, Windows 입력 볼륨을 확인하거나 "
                "다른 마이크를 골라 주세요.", "bad")
    db = 20 * math.log10(max(peak, 1e-9))
    if peak < 0.05:
        return (f"≈ 아주 작게 들어와요 (최대 {db:.0f} dB). 말하지 않았다면 정상이에요. 말하면서 다시 해 보세요.", "warn")
    return f"✓ 소리가 잘 들어와요 (최대 {db:.0f} dB).", "ok"


def _set_tts_voice(tts, voice: str) -> None:
    """FallbackTTS(SupertonicTTS) 음색 바꾸기. 모델이 이미 올라와 있으면 새 음색 스타일을 불러온다."""
    primary = getattr(tts, "primary", tts)
    if not hasattr(primary, "voice"):
        return
    primary.voice = voice
    inner = getattr(primary, "_tts", None)
    if inner is not None:
        primary._style = inner.get_voice_style(voice)
