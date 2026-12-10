"""현재 작업과 도구 실행 이력 (FR-62, FR-65)."""
from __future__ import annotations

from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

ICON = {"success": "✓ 완료", "unverified": "≈ 확인 불가", "failed": "✗ 실패", "error": "✗ 오류",
        "timeout": "⏱ 시간 초과", "unknown_tool": "⛔ 미등록", "invalid_args": "⛔ 잘못된 인자",
        "denied": "🚫 거부", "cancelled": "– 중단"}

# 이력 보기 필터 (FR-65)
FILTERS = {"전체": None, "완료": {"success"}, "확인 불가": {"unverified"},
           "실패·오류": {"failed", "error", "timeout", "unknown_tool", "invalid_args"},
           "거부·중단": {"denied", "cancelled"}, "승인한 작업": "approved"}


class TaskWidget(QWidget):
    COLUMNS = ["시각", "도구", "결과", "승인", "인자", "내용"]

    def __init__(self) -> None:
        super().__init__()
        self.current = QLabel("현재 작업: 없음")
        self.current.setStyleSheet("font-weight:bold; color:#3fe0ff;")
        self.refresh_btn = QPushButton("새로고침")
        self.filter = QComboBox()
        self.filter.addItems(list(FILTERS))
        self.tool_filter = QComboBox()
        self.tool_filter.addItem("모든 도구")
        self.count = QLabel("")
        top = QHBoxLayout()
        top.addWidget(self.current, 1)
        top.addWidget(self.filter)
        top.addWidget(self.tool_filter)
        top.addWidget(self.count)
        top.addWidget(self.refresh_btn)
        self._records: list = []
        self.filter.currentTextChanged.connect(lambda _t: self._render())
        self.tool_filter.currentTextChanged.connect(lambda _t: self._render())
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
        self._records = list(records)
        tools = sorted({r.tool_name for r in self._records})
        current = self.tool_filter.currentText()
        self.tool_filter.blockSignals(True)
        self.tool_filter.clear()
        self.tool_filter.addItems(["모든 도구", *tools])
        self.tool_filter.setCurrentText(current if current in tools else "모든 도구")
        self.tool_filter.blockSignals(False)
        self._render()

    def visible_records(self) -> list:
        f = FILTERS.get(self.filter.currentText())
        tool = self.tool_filter.currentText()
        out = []
        for r in self._records:
            if tool != "모든 도구" and r.tool_name != tool:
                continue
            if f == "approved" and r.approved != 1:
                continue
            if isinstance(f, set) and r.outcome not in f:
                continue
            out.append(r)
        return out

    def _render(self) -> None:
        records = self.visible_records()
        self.count.setText(f"{len(records)}건")
        self.table.setRowCount(len(records))
        for i, r in enumerate(records):
            appr = {None: "", 1: "승인", 0: "거부"}.get(r.approved, "")
            cells = [r.started_at[5:19].replace("T", " "), r.tool_name, ICON.get(r.outcome, r.outcome), appr,
                     r.args_json, r.message]
            for j, c in enumerate(cells):
                self.table.setItem(i, j, QTableWidgetItem(str(c)))
        self.table.resizeColumnsToContents()
