"""대화 화면: 말풍선 목록 + 입력창 (FR-60, FR-03 스트리밍)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

STYLE = {
    "user": ("#1f6feb", "white", Qt.AlignmentFlag.AlignRight),
    "assistant": ("#f0f2f5", "#111", Qt.AlignmentFlag.AlignLeft),
    "tool": ("#fff8e1", "#5d4200", Qt.AlignmentFlag.AlignLeft),
    "error": ("#fdecea", "#8a1c13", Qt.AlignmentFlag.AlignLeft),
    "info": ("transparent", "#666", Qt.AlignmentFlag.AlignHCenter),
}


class Bubble(QLabel):
    def __init__(self, text: str, kind: str) -> None:
        super().__init__(text)
        self.kind = kind
        bg, fg, _ = STYLE[kind]
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        font = self.font()
        font.setPixelSize(12 if kind in ("tool", "info") else 14)  # 너비 계산과 같은 글꼴을 쓰도록 코드로 지정
        self.setFont(font)
        self.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:10px; padding:8px 12px;")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.setMaximumWidth(self.MAX_WIDTH)
        self._fit()

    MAX_WIDTH = 620

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self._fit()

    def append(self, piece: str) -> None:
        self.setText(self.text() + piece)

    def _fit(self) -> None:
        """줄바꿈 QLabel은 너비를 아주 좁게 잡는 Qt 특성이 있어, 글 길이에 맞춰 최소 너비를 정한다."""
        fm = self.fontMetrics()
        longest = max((fm.horizontalAdvance(line) for line in (self.text() or " ").split("\n")), default=0)
        self.setMinimumWidth(min(self.MAX_WIDTH, longest + 30))


class ChatView(QScrollArea):
    """말풍선을 위에서 아래로 쌓는다. 새 내용이 오면 맨 아래로 스크롤."""

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        self._layout = QVBoxLayout(inner)
        self._layout.setSpacing(6)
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
        row.addWidget(b)
        if align == Qt.AlignmentFlag.AlignLeft:
            row.addStretch(1)
        if align == Qt.AlignmentFlag.AlignHCenter:
            row.insertStretch(0, 1)
            row.addStretch(1)
        self._layout.insertLayout(self._layout.count() - 1, row)
        self.bubbles.append(b)
        return b

    def clear(self) -> None:
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            lay = item.layout()
            if lay is not None:
                while lay.count():
                    w = lay.takeAt(0).widget()
                    if w is not None:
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
        self.setPlaceholderText("메시지를 입력하고 Enter (줄바꿈은 Shift+Enter)")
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
        self.send_btn = QPushButton("보내기")
        self.cancel_btn = QPushButton("중단")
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
