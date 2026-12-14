"""설정 화면 (FR-63). 바꾼 값은 바로 적용되고 DB에 저장돼 다시 켜도 유지된다 (FR-50, Phase 7).

권한 단계·허용 폴더는 화면에서 바꿀 수 없다 (.env 전용). 도구별 제한은 '줄이는' 방향만 가능하다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QListWidget, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

VOICES = [f"F{i}" for i in range(1, 6)] + [f"M{i}" for i in range(1, 6)]
DEFAULT_MIC = "Windows 기본 장치"


class SettingsWidget(QWidget):
    apply_requested = Signal(dict)   # {"model": str, "tts_voice": str, "tts_for_text": bool}
    refresh_models = Signal()
    tool_changed = Signal(str, bool, bool)   # (도구, 사용, 항상 승인)
    mic_selected = Signal(str)               # 장치 이름, "" = Windows 기본
    mic_test_requested = Signal()
    wake_toggled = Signal(bool)              # "고라야"로 부르기 켜기/끄기 (바로 적용·저장)
    window_option = Signal(str, bool)        # ("frameless" | "close_to_tray", 켬) 바로 적용·저장

    def __init__(self) -> None:
        super().__init__()
        self._loading_tools = False
        self.model = QComboBox()
        self.model.setEditable(False)
        self.model_refresh = QPushButton("모델 목록 새로고침")
        self.voice = QComboBox()
        self.voice.addItems(VOICES)
        self.tts_for_text = QCheckBox("텍스트 입력의 응답도 소리로 읽기")
        self.apply_btn = QPushButton("적용")
        self.notice = QLabel("")
        self.notice.setProperty("tone", "ok")

        conv = QGroupBox("대화 모델")
        f1 = QFormLayout(conv)
        f1.addRow("LLM 모델", self.model)
        f1.addRow("", self.model_refresh)

        voice = QGroupBox("음성")
        f2 = QFormLayout(voice)
        f2.addRow("TTS 음색", self.voice)
        f2.addRow("", self.tts_for_text)
        self.stt_label = QLabel("-")
        self.mic_label = QLabel("-")
        self.mic = QComboBox()
        self.mic.addItem(DEFAULT_MIC)
        self.mic_test_btn = QPushButton("마이크 테스트")
        self.mic_test_btn.setToolTip("1.5초 동안 녹음해서 소리가 들어오는지 봅니다. 누른 뒤 말해 보세요.")
        self.mic_result = QLabel("")
        self.mic_result.setWordWrap(True)
        mic_row = QHBoxLayout()
        mic_row.addWidget(self.mic, 1)
        mic_row.addWidget(self.mic_test_btn)
        f2.addRow("음성 인식", self.stt_label)
        f2.addRow("마이크 선택", mic_row)
        f2.addRow("", self.mic_result)
        f2.addRow("사용 중인 마이크", self.mic_label)
        self.wake = QCheckBox("'고라야'로 부르기 (F9 없이 말로 부르기)")
        self.wake.setToolTip("마이크를 계속 열어 두고 '고라야'로 시작하는 말에만 반응해요. 녹음은 저장하지 않아요.")
        self.wake_hint = QLabel("켜면 마이크가 계속 듣고 있어요. 고라가 대답하는 중에도 '고라야 …'로 끊고 새로 "
                                "말할 수 있어요('고라야 그만'은 멈추기만). 녹음은 저장되지 않고 이 PC 안에서만 처리돼요. "
                                "블루투스 헤드셋 마이크는 켜 두는 동안 통화 음질로 바뀌니, 노트북 마이크나 "
                                "동글 연결을 권해요.")
        self.wake_hint.setWordWrap(True)
        self.wake_hint.setProperty("muted", True)
        f2.addRow("호출어", self.wake)
        f2.addRow("", self.wake_hint)

        window = QGroupBox("창")
        fw = QFormLayout(window)
        self.frameless = QCheckBox("HUD 테두리 없는 창 (위쪽 띠를 끌어 옮기고, 가장자리를 끌어 크기 조절)")
        self.close_to_tray = QCheckBox("✕를 누르면 끄지 않고 트레이(오른쪽 아래 알림 영역)로 숨기기")
        self.close_to_tray.setToolTip("완전히 끄려면 트레이 아이콘 메뉴의 '종료'를 누르세요")
        fw.addRow(self.frameless)
        fw.addRow(self.close_to_tray)
        self.frameless.toggled.connect(lambda on: self.window_option.emit("frameless", on))
        self.close_to_tray.toggled.connect(lambda on: self.window_option.emit("close_to_tray", on))

        safety = QGroupBox("권한·허용 범위 (안전을 위해 화면에서는 바꿀 수 없어요. 바꾸려면 .env)")
        f3 = QFormLayout(safety)
        self.level_label = QLabel("-")
        self.level_label.setWordWrap(True)
        self.roots = QListWidget()
        self.roots.setMaximumHeight(80)
        self.apps = QListWidget()
        self.apps.setMaximumHeight(110)
        f3.addRow("권한 단계", self.level_label)
        f3.addRow("허용 폴더", self.roots)
        f3.addRow("허용 프로그램", self.apps)

        tools = QGroupBox("도구별 제한 (끄거나 '항상 확인'으로 더 조심스럽게만 할 수 있어요)")
        tl = QVBoxLayout(tools)
        self.tools = QTableWidget(0, 4)
        self.tools.setHorizontalHeaderLabels(["도구", "사용", "항상 확인", "설명"])
        self.tools.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tools.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tools.verticalHeader().setVisible(False)
        self.tools.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tools.setMinimumHeight(220)
        self.tools.itemChanged.connect(self._tool_item_changed)
        tl.addWidget(self.tools)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addWidget(conv)
        lay.addWidget(voice)
        lay.addWidget(window)
        lay.addWidget(self.apply_btn)
        lay.addWidget(self.notice)
        lay.addWidget(tools)
        lay.addWidget(safety)
        note = QLabel("※ 모델·음색·소리로 읽기·마이크·호출어·창 설정과 도구별 제한은 저장되어 다시 켜도 유지돼요.")
        note.setProperty("muted", True)
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        self.apply_btn.clicked.connect(self._apply)
        self.model_refresh.clicked.connect(self.refresh_models.emit)
        self._loading_mics = False
        self.mic.currentIndexChanged.connect(self._mic_changed)
        self.mic_test_btn.clicked.connect(self.mic_test_requested.emit)
        self.wake.toggled.connect(self.wake_toggled.emit)

    def set_mics(self, names: list[str], current: str) -> None:
        """입력 장치 목록. current: 저장된 이름 ("" = 기본)."""
        self._loading_mics = True
        self.mic.clear()
        self.mic.addItem(DEFAULT_MIC)
        items = list(names)
        if current and current not in items:
            items.append(current)       # 지금 연결 안 된 장치도 선택값으로 보여 줌
        self.mic.addItems(items)
        self.mic.setCurrentText(current or DEFAULT_MIC)
        self._loading_mics = False

    def set_window_options(self, *, frameless: bool, close_to_tray: bool) -> None:
        for box, on in ((self.frameless, frameless), (self.close_to_tray, close_to_tray)):
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)

    def set_wake(self, on: bool) -> None:
        """신호 없이 체크 상태만 맞춘다 (저장값 복원·실패 시 되돌리기)."""
        self.wake.blockSignals(True)
        self.wake.setChecked(on)
        self.wake.blockSignals(False)

    def selected_mic(self) -> str:
        text = self.mic.currentText()
        return "" if text == DEFAULT_MIC else text

    def _mic_changed(self, _i: int) -> None:
        if not self._loading_mics:
            self.mic_selected.emit(self.selected_mic())

    def show_mic_result(self, text: str, tone: str) -> None:
        from gui import theme as T
        color = {"ok": T.GREEN, "warn": T.AMBER, "bad": T.RED}.get(tone, T.MUTED)
        self.mic_result.setStyleSheet(f"color:{color};")
        self.mic_result.setText(text)

    def set_models(self, models: list[str], current: str) -> None:
        self.model.clear()
        names = list(models)
        if current not in names:
            names.insert(0, current)
        self.model.addItems(names)
        self.model.setCurrentText(current)

    def set_values(self, *, voice: str, tts_for_text: bool) -> None:
        self.voice.setCurrentText(voice)
        self.tts_for_text.setChecked(tts_for_text)

    def set_safety(self, level_text: str, roots: list[str], apps: list[str]) -> None:
        self.level_label.setText(level_text)
        self.roots.clear()
        self.roots.addItems(roots or ["(없음)"])
        self.apps.clear()
        self.apps.addItems(apps or ["(없음)"])

    def set_tools(self, rows: list[dict]) -> None:
        """rows: Assistant.tool_restrictions() 결과."""
        self._loading_tools = True
        self.tools.setRowCount(len(rows))
        for i, r in enumerate(rows):
            name = QTableWidgetItem(r["name"])
            use = QTableWidgetItem()
            use.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            use.setCheckState(Qt.CheckState.Checked if r["enabled"] else Qt.CheckState.Unchecked)
            use.setData(Qt.ItemDataRole.UserRole, r["name"])
            ask = QTableWidgetItem("원래 확인" if r["ask_fixed"] else "")
            flags = Qt.ItemFlag.ItemIsUserCheckable
            if not r["ask_fixed"]:  # 원래 승인이 필요한 도구는 끌 수 없음 (체크 고정)
                flags |= Qt.ItemFlag.ItemIsEnabled
            ask.setFlags(flags)
            ask.setCheckState(Qt.CheckState.Checked if r["always_ask"] else Qt.CheckState.Unchecked)
            ask.setData(Qt.ItemDataRole.UserRole, r["name"])
            desc = QTableWidgetItem(r["description"])
            desc.setToolTip(r["description"])
            for j, item in enumerate((name, use, ask, desc)):
                self.tools.setItem(i, j, item)
        self.tools.resizeColumnsToContents()
        self.tools.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._loading_tools = False

    def _tool_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading_tools or item.column() not in (1, 2):
            return
        row = item.row()
        name = self.tools.item(row, 1).data(Qt.ItemDataRole.UserRole)
        enabled = self.tools.item(row, 1).checkState() == Qt.CheckState.Checked
        ask = self.tools.item(row, 2).checkState() == Qt.CheckState.Checked
        self.tool_changed.emit(name, enabled, ask)

    def _apply(self) -> None:
        self.apply_requested.emit({"model": self.model.currentText(), "tts_voice": self.voice.currentText(),
                                   "tts_for_text": self.tts_for_text.isChecked()})
