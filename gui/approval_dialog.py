"""위험 작업 승인 다이얼로그 (FR-23, FR-62). 기본 선택은 '취소', 시간이 지나면 자동 취소."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from gui.bridge import PendingApproval


class ApprovalDialog(QDialog):
    def __init__(self, pending: PendingApproval, parent=None) -> None:
        super().__init__(parent)
        self.pending = pending
        req = pending.request
        self.setWindowTitle("작업 승인 필요")
        self.setModal(True)
        self.remaining = int(req.timeout_s)
        title = QLabel(f"🔐 위험도 <b>{req.risk.label}</b> 작업을 실행하려고 해요.")
        title.setTextFormat(Qt.TextFormat.RichText)
        self.summary = QLabel(req.summary)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)  # 경로·문자열을 HTML로 해석하지 않음
        self.summary.setStyleSheet("font-size:15px; padding:8px; background:#fff8e1; border-radius:6px;")
        self.countdown = QLabel()
        self.countdown.setStyleSheet("color:#777;")
        self.buttons = QDialogButtonBox()
        self.run_btn = self.buttons.addButton("실행", QDialogButtonBox.ButtonRole.AcceptRole)
        self.cancel_btn = self.buttons.addButton("취소", QDialogButtonBox.ButtonRole.RejectRole)
        self.cancel_btn.setDefault(True)   # Enter를 눌러도 취소
        self.cancel_btn.setAutoDefault(True)
        self.run_btn.setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(self.summary)
        lay.addWidget(self.countdown)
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
