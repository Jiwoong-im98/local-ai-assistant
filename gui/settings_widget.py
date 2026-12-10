"""설정 화면 (FR-63). 바꾼 값은 지금 실행 중인 비서에 바로 적용된다.

재시작 후에도 유지(저장)하는 기능은 Phase 7(FR-50)에서 만든다. 지금은 .env가 기본값이다.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QListWidget, QPushButton,
                               QVBoxLayout, QWidget)

VOICES = [f"F{i}" for i in range(1, 6)] + [f"M{i}" for i in range(1, 6)]


class SettingsWidget(QWidget):
    apply_requested = Signal(dict)   # {"model": str, "tts_voice": str, "tts_for_text": bool}
    refresh_models = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.model = QComboBox()
        self.model.setEditable(False)
        self.model_refresh = QPushButton("모델 목록 새로고침")
        self.voice = QComboBox()
        self.voice.addItems(VOICES)
        self.tts_for_text = QCheckBox("텍스트 입력의 응답도 소리로 읽기")
        self.apply_btn = QPushButton("적용")
        self.notice = QLabel("")
        self.notice.setStyleSheet("color:#2e7d32;")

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
        f2.addRow("음성 인식", self.stt_label)
        f2.addRow("마이크", self.mic_label)

        safety = QGroupBox("권한·허용 범위 (변경은 .env, 저장 화면은 Phase 7)")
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

        lay = QVBoxLayout(self)
        lay.addWidget(conv)
        lay.addWidget(voice)
        lay.addWidget(safety)
        lay.addWidget(self.apply_btn)
        lay.addWidget(self.notice)
        note = QLabel("※ 여기서 바꾼 값은 프로그램을 다시 켜면 .env 값으로 돌아갑니다 (저장 기능은 Phase 7).")
        note.setStyleSheet("color:#777; font-size:12px;")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        self.apply_btn.clicked.connect(self._apply)
        self.model_refresh.clicked.connect(self.refresh_models.emit)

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

    def _apply(self) -> None:
        self.apply_requested.emit({"model": self.model.currentText(), "tts_voice": self.voice.currentText(),
                                   "tts_for_text": self.tts_for_text.isChecked()})
