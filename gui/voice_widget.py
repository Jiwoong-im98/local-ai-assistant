"""음성 입력 버튼과 상태 표시 (FR-61). 버튼(또는 F9)을 누르고 있는 동안 녹음한다."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from gui import theme as T


class VoiceWidget(QWidget):
    ptt_pressed = Signal()
    ptt_released = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.button = QPushButton("◉  누르고 말하기    F9")
        self.button.setObjectName("ptt")
        self.button.setMinimumHeight(44)
        self.button.setMinimumWidth(190)
        self.button.setToolTip("누르고 있는 동안 녹음하고, 떼면 인식해서 답합니다")
        self.state_label = QLabel()
        self.device_label = QLabel()
        self.device_label.setFont(T.font("hud", 11, spacing=1))
        self.device_label.setProperty("muted", True)
        self.device_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.device_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.state_label.setFont(T.font("hud", 13, bold=True, spacing=1.5))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 2)
        lay.setSpacing(14)
        lay.addWidget(self.button)
        lay.addWidget(self.state_label)
        lay.addStretch(1)
        lay.addWidget(self.device_label)
        self.button.pressed.connect(self.ptt_pressed.emit)
        self.button.released.connect(self.ptt_released.emit)
        self.set_state("준비 중")

    def set_state(self, state: str) -> None:
        color, code = T.STATE_STYLE.get(state, (T.MUTED, ""))
        self.state_label.setText(f"● {state}" + (f"  ·  {code}" if code else ""))
        self.state_label.setStyleSheet(f"color:{color};")
        self.button.setDown(state == "녹음 중")

    def set_devices(self, text: str) -> None:
        self.device_label.setText(f"MIC  {text}" if text else "")

    def set_available(self, ok: bool, reason: str = "") -> None:
        self.button.setEnabled(ok)
        if not ok:
            self.set_state("사용 불가")
            self.button.setToolTip(reason or "음성 기능을 쓸 수 없어요")
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
