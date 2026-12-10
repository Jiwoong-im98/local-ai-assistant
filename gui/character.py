"""캐릭터 '고라(GORA)' — 상태에 따라 표정과 말을 바꾼다.

이미지는 사용자가 준 캐릭터 시트(stages/06_gui/references/gora_sheet.png)에서 잘라 gui/assets/gora/에 둔다.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

ASSETS = Path(__file__).resolve().parent / "assets" / "gora"
NAME = "고라"

# 표정 이름 → 파일
MOODS = ("neutral", "happy", "thinking", "curious", "surprised", "sad", "sleepy", "cheer", "listening", "speaking")

# 음성·AI 상태 → (표정, 고라의 말)
STATE_MOOD = {
    "대기": ("neutral", "무엇을 도와드릴까요?"),
    "준비 중": ("sleepy", "잠깐만요, 귀를 깨우는 중이에요…"),
    "녹음 중": ("listening", "듣고 있어요…"),
    "인식 중": ("thinking", "무슨 말인지 알아듣는 중…"),
    "생각 중": ("thinking", "생각 중이에요…"),
    "말하는 중": ("happy", "말하는 중!"),
    "오류": ("sad", "앗, 문제가 생겼어요."),
    "사용 불가": ("sad", "지금은 목소리를 들을 수 없어요."),
    "승인 대기": ("curious", "이거 해도 될까요?"),
    "중단하는 중": ("surprised", "멈출게요!"),
}
SLEEP_AFTER_MS = 3 * 60 * 1000  # 3분 동안 아무 일이 없으면 졸린 얼굴


@lru_cache(maxsize=32)
def pixmap(mood: str) -> QPixmap:
    path = ASSETS / f"{mood}.png"
    pm = QPixmap(str(path))
    return pm if not pm.isNull() else QPixmap(str(ASSETS / "neutral.png"))


def rounded(pm: QPixmap, size: int, radius: float | None = None) -> QPixmap:
    """정사각형으로 잘라 둥근 모서리(또는 원)로 만든다."""
    side = min(pm.width(), pm.height())
    square = pm.copy((pm.width() - side) // 2, 0, side, side).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    r = size / 2 if radius is None else radius
    path.addRoundedRect(QRectF(0, 0, size, size), r, r)
    p.setClipPath(path)
    p.drawPixmap(0, 0, square)
    p.end()
    return out


def app_icon() -> QIcon:
    return QIcon(str(ASSETS / "app_icon.png"))


def avatar(size: int = 34) -> QPixmap:
    """대화창 아바타: 원형 얼굴 + 시안 테두리."""
    from gui import theme as T
    face = rounded(pixmap("neutral"), size - 4)
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.drawPixmap(2, 2, face)
    p.setPen(QPen(T.qcolor(T.CYAN), 1.5))
    p.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    p.end()
    return out


class CharacterPanel(QWidget):
    """리액터 코어 속 고라 + 상태 표시 + 고라의 한마디. set_state(상태)·flash(표정, 말)로 바꾼다."""

    def __init__(self, size: int = 236) -> None:
        from gui import theme as T
        from gui.hud import ReactorCore
        super().__init__()
        self.size = size
        self.mood = ""
        self.base_state = "대기"
        self.core = ReactorCore(size)
        self.face = self.core
        self.name = QLabel(f"{NAME}  <span style='color:{T.MUTED}; font-size:12px; letter-spacing:3px;'>GORA</span>")
        self.name.setTextFormat(Qt.TextFormat.RichText)
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name.setFont(T.font("hud", 20, bold=True))
        self.name.setStyleSheet(f"color:{T.TEXT};")
        self.state_label = QLabel()
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_label.setFont(T.font("hud", 12, bold=True, spacing=2.5))
        self.says = QLabel()
        self.says.setWordWrap(True)
        self.says.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.says.setMinimumHeight(44)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.core, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.name)
        lay.addWidget(self.state_label)
        lay.addWidget(self.says)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(lambda: self.set_state(self.base_state))
        self._sleep_timer = QTimer(self)
        self._sleep_timer.setSingleShot(True)
        self._sleep_timer.timeout.connect(self._doze)
        self.set_state("대기")

    def _paint_state(self, state: str, color: str | None = None) -> None:
        from gui import theme as T
        c, code = T.STATE_STYLE.get(state, (T.CYAN, state.upper()))
        c = color or c
        self.core.set_state(state)
        if color:
            self.core.set_color(color)
        self.state_label.setText(f"◢ {code} ◣  {state}")
        self.state_label.setStyleSheet(f"color:{c};")
        self._says_color(c)

    def _says_color(self, c: str) -> None:
        from gui import theme as T
        self.says.setStyleSheet(f"background:rgba(10,21,34,0.9); border:1px solid {T.LINE}; border-left:3px solid {c};"
                                f"border-radius:2px; padding:8px 10px; color:{T.TEXT}; font-size:13px;")

    def _show(self, mood: str, text: str) -> None:
        if mood != self.mood:
            self.mood = mood
            self.core.set_face(rounded(pixmap(mood), self.size))
        self.says.setText(text)

    def set_state(self, state: str, text: str | None = None) -> None:
        """기본 상태를 바꾼다 (대기·녹음 중·생각 중 …)."""
        self.base_state = state
        self._flash_timer.stop()
        mood, default_text = STATE_MOOD.get(state, ("neutral", state))
        self._show(mood, text or default_text)
        self._paint_state(state)
        if state == "대기":
            self._sleep_timer.start(SLEEP_AFTER_MS)
        else:
            self._sleep_timer.stop()

    FLASH_COLOR = {"cheer": "#47f5a0", "happy": "#47f5a0", "sad": "#ff5468", "surprised": "#ff5468",
                   "curious": "#ffb547"}

    def flash(self, mood: str, text: str, ms: int = 2500) -> None:
        """잠깐 다른 표정을 보였다가 기본 상태로 돌아간다 (작업 성공·거부 등)."""
        self._show(mood, text)
        if mood in self.FLASH_COLOR:
            self.core.set_color(self.FLASH_COLOR[mood])
            self._says_color(self.FLASH_COLOR[mood])
        self._flash_timer.start(ms)

    def wake(self) -> None:
        if self.mood == "sleepy" and self.base_state == "대기":
            self.set_state("대기")
        elif self.base_state == "대기":
            self._sleep_timer.start(SLEEP_AFTER_MS)

    def _doze(self) -> None:
        if self.base_state == "대기":
            self._show("sleepy", "조금 졸려요… 불러 주시면 일어날게요.")
            self.core.set_color("#5b7f99")
