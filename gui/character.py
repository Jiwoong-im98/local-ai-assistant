"""캐릭터 '고라(GORA)' — 상태에 따라 표정과 말을 바꾼다.

이미지는 사용자가 준 캐릭터 시트(stages/06_gui/references/gora_sheet.png)에서 잘라 gui/assets/gora/에 둔다.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPixmap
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
    return rounded(pixmap("neutral"), size)


class CharacterPanel(QWidget):
    """큰 표정 + 이름 + 말풍선 한 줄. set_state(상태)·flash(표정, 말)로 바꾼다."""

    def __init__(self, size: int = 168) -> None:
        super().__init__()
        self.size = size
        self.mood = ""
        self.base_state = "대기"
        self.face = QLabel()
        self.face.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.face.setFixedSize(size + 8, size + 8)
        self.name = QLabel(f"{NAME} <span style='color:#a08a72; font-size:12px;'>GORA</span>")
        self.name.setTextFormat(Qt.TextFormat.RichText)
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name.setStyleSheet("font-size:20px; font-weight:bold; color:#6b4423;")
        self.says = QLabel()
        self.says.setWordWrap(True)
        self.says.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.says.setStyleSheet("background:white; border:1px solid #eadbc8; border-radius:12px; padding:8px;"
                                "color:#5a4632; font-size:13px;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.face, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.name)
        lay.addWidget(self.says)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(lambda: self.set_state(self.base_state))
        self._sleep_timer = QTimer(self)
        self._sleep_timer.setSingleShot(True)
        self._sleep_timer.timeout.connect(self._doze)
        self.set_state("대기")

    def _show(self, mood: str, text: str) -> None:
        if mood != self.mood:
            self.mood = mood
            self.face.setPixmap(rounded(pixmap(mood), self.size, radius=24))
        self.says.setText(text)

    def set_state(self, state: str, text: str | None = None) -> None:
        """기본 상태를 바꾼다 (대기·녹음 중·생각 중 …)."""
        self.base_state = state
        self._flash_timer.stop()
        mood, default_text = STATE_MOOD.get(state, ("neutral", state))
        self._show(mood, text or default_text)
        if state == "대기":
            self._sleep_timer.start(SLEEP_AFTER_MS)
        else:
            self._sleep_timer.stop()

    def flash(self, mood: str, text: str, ms: int = 2500) -> None:
        """잠깐 다른 표정을 보였다가 기본 상태로 돌아간다 (작업 성공·거부 등)."""
        self._show(mood, text)
        self._flash_timer.start(ms)

    def wake(self) -> None:
        if self.mood == "sleepy" and self.base_state == "대기":
            self.set_state("대기")
        elif self.base_state == "대기":
            self._sleep_timer.start(SLEEP_AFTER_MS)

    def _doze(self) -> None:
        if self.base_state == "대기":
            self._show("sleepy", "조금 졸려요… 불러 주시면 일어날게요.")
