"""현재 작업과 도구 실행 이력 (FR-62, FR-65)."""
from __future__ import annotations

from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

ICON = {"success": "✓ 완료", "unverified": "≈ 확인 불가", "failed": "✗ 실패", "error": "✗ 오류",
        "timeout": "⏱ 시간 초과", "unknown_tool": "⛔ 미등록", "invalid_args": "⛔ 잘못된 인자",
        "denied": "🚫 거부", "cancelled": "– 중단"}


class TaskWidget(QWidget):
    COLUMNS = ["시각", "도구", "결과", "승인", "인자", "내용"]

    def __init__(self) -> None:
        super().__init__()
        self.current = QLabel("현재 작업: 없음")
        self.current.setStyleSheet("font-weight:bold;")
        self.refresh_btn = QPushButton("새로고침")
        top = QHBoxLayout()
        top.addWidget(self.current, 1)
        top.addWidget(self.refresh_btn)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)

    def set_current(self, text: str | None) -> None:
        self.current.setText(f"현재 작업: {text or '없음'}")

    def show_records(self, records) -> None:
        """records: database.task_history.TaskRecord 목록 (최신순)."""
        self.table.setRowCount(len(records))
        for i, r in enumerate(records):
            appr = {None: "", 1: "승인", 0: "거부"}.get(r.approved, "")
            cells = [r.started_at[5:19].replace("T", " "), r.tool_name, ICON.get(r.outcome, r.outcome), appr,
                     r.args_json, r.message]
            for j, c in enumerate(cells):
                self.table.setItem(i, j, QTableWidgetItem(str(c)))
        self.table.resizeColumnsToContents()
