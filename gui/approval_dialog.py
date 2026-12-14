"""위험 작업 승인 다이얼로그 (FR-23, FR-62). 기본 선택은 '취소', 시간이 지나면 자동 취소."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout

from gui import theme as T
from gui.bridge import PendingApproval
from gui.character import NAME, pixmap, rounded


class ApprovalDialog(QDialog):
    def __init__(self, pending: PendingApproval, parent=None) -> None:
        super().__init__(parent)
        self.pending = pending
        req = pending.request
        self.setWindowTitle("작업 승인 필요")
        self.setModal(True)
        self.setMinimumWidth(500)
        self.setStyleSheet(f"QDialog {{ background:{T.BG}; border:1px solid {T.AMBER}; }}")
        self.remaining = int(req.timeout_s)
        head = QLabel("⚠  AUTHORIZATION REQUIRED")
        head.setFont(T.font("hud", 13, bold=True, spacing=2.5))
        head.setStyleSheet(f"color:{T.AMBER};")
        title = QLabel(f"{NAME}가 위험도 <b style='color:{T.AMBER}'>{req.risk.label}</b> 작업을 하려고 해요. 해도 될까요?")
        title.setWordWrap(True)
        title.setStyleSheet(f"font-size:14px; color:{T.TEXT};")
        title.setTextFormat(Qt.TextFormat.RichText)
        # 요약이 '한 줄\n\n본문' 이면 본문은 스크롤 상자로 (예: 화면에서 읽은 글을 보내기 전 확인)
        first, _, body = req.summary.partition("\n\n")
        self.detail: QPlainTextEdit | None = None
        if body.strip():
            self.detail = QPlainTextEdit(body)
            self.detail.setReadOnly(True)
            self.detail.setMinimumHeight(140)
            self.detail.setMaximumHeight(260)
            self.detail.setStyleSheet(f"font-size:13px; color:{T.TEXT}; background:rgba(0,0,0,0.25);"
                                      f"border:1px solid #5a4318; border-radius:2px;")
        self.summary = QLabel(first if body.strip() else req.summary)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)  # 경로·문자열을 HTML로 해석하지 않음
        self.summary.setStyleSheet(f"font-size:16px; font-weight:bold; padding:12px; background:rgba(255,181,71,0.08);"
                                   f"border:1px solid #5a4318; border-left:3px solid {T.AMBER}; border-radius:2px;"
                                   f"color:#ffe2b3;")
        face = QLabel()
        face.setPixmap(rounded(pixmap("curious"), 88))
        face.setStyleSheet(f"border:2px solid {T.AMBER}; border-radius:46px;")
        face.setFixedSize(92, 92)
        self.countdown = QLabel()
        self.countdown.setProperty("muted", True)
        self.countdown.setFont(T.font("hud", 12, spacing=1))
        self.buttons = QDialogButtonBox()
        self.run_btn = self.buttons.addButton("실행", QDialogButtonBox.ButtonRole.AcceptRole)
        self.cancel_btn = self.buttons.addButton("취소", QDialogButtonBox.ButtonRole.RejectRole)
        self.run_btn.setObjectName("danger")
        self.cancel_btn.setDefault(True)   # Enter를 눌러도 취소
        self.cancel_btn.setAutoDefault(True)
        self.run_btn.setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        for b in (self.run_btn, self.cancel_btn):
            b.setMinimumSize(96, 34)
        text = QVBoxLayout()
        text.addWidget(head)
        text.addWidget(title)
        text.addWidget(self.summary)
        if self.detail is not None:
            text.addWidget(self.detail)
            self.setMinimumWidth(620)
        text.addWidget(self.countdown)
        top = QHBoxLayout()
        top.addWidget(face, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(text, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 12)
        lay.addLayout(top)
        lay.addWidget(self.buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._update()
        self.finished.connect(self._finish)
        self.cancel_btn.setFocus()

    def _update(self) -> None:
        self.countdown.setText(f"{self.remaining}초 안에 고르지 않으면 취소돼요.")

    def _tick(self) -> None:
        self.remaining -= 1
        if self.remaining <= 0 or self.pending.event.is_set():
            self.reject()
            return
        self._update()

    def _finish(self, result: int) -> None:
        self.timer.stop()
        self.pending.resolve(result == QDialog.DialogCode.Accepted)
