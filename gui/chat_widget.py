"""대화 화면: 말풍선 목록 + 입력창 (FR-60, FR-03 스트리밍)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from gui import theme as T

# 말풍선 종류 → (배경, 글자색, 정렬). HUD 테마 (화면정의서 v0.3)
STYLE = {
    "user": (T.USER_BG, T.TEXT, Qt.AlignmentFlag.AlignRight),
    "assistant": ("rgba(11,26,42,0.92)", T.TEXT, Qt.AlignmentFlag.AlignLeft),
    "tool": ("rgba(71,245,160,0.06)", T.GREEN, Qt.AlignmentFlag.AlignLeft),
    "error": ("rgba(255,84,104,0.10)", "#ffb3bd", Qt.AlignmentFlag.AlignLeft),
    "info": ("transparent", T.MUTED, Qt.AlignmentFlag.AlignHCenter),
}
# 종류 → (테두리, 강조 막대 쪽, 강조색)
BORDER = {"user": (T.CYAN_DIM, "right", T.CYAN), "assistant": (T.LINE, "left", T.CYAN),
          "tool": ("#174a3a", "left", T.GREEN), "error": ("#5a1f2a", "left", T.RED)}
FONT = {"user": ("body", 14), "assistant": ("body", 14), "tool": ("mono", 12), "error": ("body", 13),
        "info": ("hud", 12)}


class Bubble(QLabel):
    def __init__(self, text: str, kind: str) -> None:
        super().__init__(text)
        self.kind = kind
        bg, fg, _ = STYLE[kind]
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setFont(T.font(*FONT[kind]))  # 너비 계산과 같은 글꼴을 쓰도록 코드로 지정
        border = ""
        if kind in BORDER:
            line, side, accent = BORDER[kind]
            border = f"border:1px solid {line}; border-{side}:3px solid {accent};"
        pad = "5px 10px" if kind in ("tool", "info") else "9px 13px"
        self.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:2px; padding:{pad}; {border}")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.limit = self.MAX_WIDTH
        self._fit()

    MAX_WIDTH = 620

    def set_limit(self, width: int) -> None:
        """대화 영역 너비에 맞춰 말풍선 최대 너비를 바꾼다 (가로 스크롤 방지)."""
        self.limit = max(160, min(self.MAX_WIDTH, width))
        self._fit()

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self._fit()

    def append(self, piece: str) -> None:
        self.setText(self.text() + piece)

    def _fit(self) -> None:
        """줄바꿈 QLabel은 너비를 아주 좁게 잡는 Qt 특성이 있어, 글 길이에 맞춰 최소 너비를 정한다."""
        fm = self.fontMetrics()
        longest = max((fm.horizontalAdvance(line) for line in (self.text() or " ").split("\n")), default=0)
        self.setMaximumWidth(self.limit)
        self.setMinimumWidth(min(self.limit, longest + 44))   # 안쪽 여백 26 + 테두리 4 + 여유


class ChatView(QScrollArea):
    """말풍선을 위에서 아래로 쌓는다. 새 내용이 오면 맨 아래로 스크롤."""

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("chatInner")
        inner.setStyleSheet("#chatInner { background:transparent; }")
        self.viewport().setStyleSheet("background:transparent;")
        self._layout = QVBoxLayout(inner)
        self._layout.setSpacing(8)
        self._layout.setContentsMargins(10, 10, 14, 10)
        self._layout.addStretch(1)
        self.setWidget(inner)
        self.bubbles: list[Bubble] = []
        self.verticalScrollBar().rangeChanged.connect(lambda _a, b: self.verticalScrollBar().setValue(b))

    def add(self, text: str, kind: str = "assistant") -> Bubble:
        b = Bubble(text, kind)
        row = QHBoxLayout()
        align = STYLE[kind][2]
        if align == Qt.AlignmentFlag.AlignRight:
            row.addStretch(1)
        if kind == "assistant":
            from gui.character import avatar
            face = QLabel()
            face.setPixmap(avatar(34))
            face.setFixedSize(36, 36)
            face.setAlignment(Qt.AlignmentFlag.AlignTop)
            row.addWidget(face, 0, Qt.AlignmentFlag.AlignTop)
        elif kind == "tool":
            row.addSpacing(40)  # 아바타 자리만큼 들여쓰기
        row.addWidget(b)
        if align == Qt.AlignmentFlag.AlignLeft:
            row.addStretch(1)
        if align == Qt.AlignmentFlag.AlignHCenter:
            row.insertStretch(0, 1)
            row.addStretch(1)
        self._layout.insertLayout(self._layout.count() - 1, row)
        self.bubbles.append(b)
        b.set_limit(self._bubble_limit())
        return b

    def _bubble_limit(self) -> int:
        return int(self.viewport().width() * 0.78) - 50  # 아바타·여백 자리

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        limit = self._bubble_limit()
        for b in self.bubbles:
            b.set_limit(limit)

    def clear(self) -> None:
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            lay = item.layout()
            if lay is not None:
                while lay.count():
                    w = lay.takeAt(0).widget()
                    if w is not None:
                        w.hide()          # 실제 삭제 전까지 남아 겹쳐 보이지 않게
                        w.deleteLater()
                lay.deleteLater()
        self.bubbles.clear()

    def texts(self, kind: str | None = None) -> list[str]:
        return [b.text() for b in self.bubbles if kind is None or b.kind == kind]


class ChatInput(QPlainTextEdit):
    """Enter: 보내기, Shift+Enter: 줄바꿈."""

    submitted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setPlaceholderText("▸ 고라에게 말 걸기…   Enter 전송 · Shift+Enter 줄바꿈")
        self.setFixedHeight(64)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(e)


class ChatWidget(QWidget):
    send_requested = Signal(str)
    cancel_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.view = ChatView()
        self.input = ChatInput()
        self.send_btn = QPushButton("전송  ▶")
        self.cancel_btn = QPushButton("■  중단")
        self.cancel_btn.setObjectName("danger")
        for btn in (self.send_btn, self.cancel_btn):
            btn.setMinimumWidth(92)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setToolTip("응답 생성·말하기를 멈춥니다")
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        col = QVBoxLayout()
        col.addWidget(self.send_btn)
        col.addWidget(self.cancel_btn)
        row.addLayout(col)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view, 1)
        lay.addLayout(row)
        self.input.submitted.connect(self._submit)
        self.send_btn.clicked.connect(self._submit)
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        self._streaming: Bubble | None = None

    def _submit(self) -> None:
        text = self.input.toPlainText().strip()
        if text and self.send_btn.isEnabled():
            self.input.clear()
            self.send_requested.emit(text)

    def set_busy(self, busy: bool) -> None:
        self.send_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)

    # 스트리밍
    def begin_reply(self) -> None:
        self._streaming = self.view.add("…", "assistant")
        self._first = True

    def append_token(self, piece: str) -> None:
        if self._streaming is None:
            self.begin_reply()
        if self._first:
            self._streaming.setText("")  # type: ignore[union-attr]
            self._first = False
        self._streaming.append(piece)  # type: ignore[union-attr]

    def end_reply(self, final_text: str | None = None, *, cancelled: bool = False) -> None:
        b = self._streaming
        self._streaming = None
        if b is None:
            return
        if final_text is not None and final_text.strip():
            b.setText(final_text)
        elif self._first or not b.text().strip():
            b.setText("(응답 없음)" if not cancelled else "(중단됨)")
        if cancelled:
            b.setText(b.text() + "  ⏹")

    def focus_input(self) -> None:
        QTimer.singleShot(0, self.input.setFocus)
