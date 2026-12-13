"""음성 입력 버튼과 상태 표시 (FR-61). 버튼(또는 F9)을 누르고 있는 동안 녹음한다."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
import math

from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QWidget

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
        self.button.setToolTip("누르고 있는 동안 녹음하고, 떼면 인식해서 답합니다. 고라가 대답하는 중에 누르면 끊고 바로 들어요")
        self.state_label = QLabel()
        self.device_label = QLabel()
        self.device_label.setFont(T.font("hud", 11, spacing=1))
        self.device_label.setProperty("muted", True)
        self.device_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.device_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.state_label.setFont(T.font("hud", 13, bold=True, spacing=1.5))
        self.meter = QProgressBar()          # 녹음 중 입력 크기 (마이크가 소리를 받는지 바로 보임)
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setFixedSize(120, 8)
        self.meter.setToolTip("마이크 입력 크기")
        self.meter.setStyleSheet(f"QProgressBar {{ background:{T.PANEL_2}; border:1px solid {T.LINE}; border-radius:2px; }}"
                                 f"QProgressBar::chunk {{ background:{T.CYAN}; }}")
        self.meter.setVisible(False)
        self.wake_label = QLabel("")         # 호출어 대기 중 표시 (마이크가 열려 있다는 것을 항상 보이게)
        self.wake_label.setFont(T.font("hud", 11, bold=True, spacing=1))
        self.wake_label.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 2)
        lay.setSpacing(14)
        lay.addWidget(self.button)
        lay.addWidget(self.state_label)
        lay.addWidget(self.meter)
        lay.addWidget(self.wake_label)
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
        self.meter.setVisible(state == "녹음 중")
        if state != "녹음 중":
            self.meter.setValue(0)

    @staticmethod
    def level_percent(rms: float) -> int:
        """RMS → 0~100 (-60dBFS = 0, 0dBFS = 100)."""
        if rms <= 1e-6:
            return 0
        return max(0, min(100, int((20 * math.log10(rms) + 60) / 60 * 100)))

    def set_level(self, rms: float) -> None:
        self.meter.setValue(self.level_percent(rms))

    def set_wake(self, mode: str) -> None:
        """mode: "" 꺼짐 / "listen" '고라야' 대기 / "follow" 호출어 없이 이어 말하기 받는 중."""
        text = {"listen": "◎ '고라야' 듣는 중", "follow": "◉ 이어서 말씀하세요"}.get(mode, "")
        color = T.GREEN if mode == "follow" else T.CYAN
        self.wake_label.setText(text)
        self.wake_label.setStyleSheet(f"color:{color};")
        self.wake_label.setVisible(bool(text))

    def set_devices(self, text: str) -> None:
        self.device_label.setText(f"MIC  {text}" if text else "")

    def set_available(self, ok: bool, reason: str = "") -> None:
        self.button.setEnabled(ok)
        if not ok:
            self.set_state("사용 불가")
            self.button.setToolTip(reason or "음성 기능을 쓸 수 없어요")
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
