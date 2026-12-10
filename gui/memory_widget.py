"""기억 관리 화면 (FR-52, FR-65): 보기·찾기·추가·수정·삭제.

이 위젯은 화면만 그린다. 실제 저장은 MainWindow가 Assistant.memory로 한다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

SOURCE_KO = {"chat": "대화 중", "manual": "직접 입력"}


class MemoryWidget(QWidget):
    add_requested = Signal(str)
    edit_requested = Signal(int, str)        # (id, 기존 내용) → MainWindow가 입력 창을 띄움
    delete_requested = Signal(int, str)
    COLUMNS = ["내용", "어디서", "저장한 때", "참고 횟수", "마지막 참고"]

    def __init__(self) -> None:
        super().__init__()
        intro = QLabel("고라가 기억하는 내용이에요. 대화 중에 \"기억해 줘\"라고 하면 여기에 저장되고, "
                       "질문과 관련 있는 기억만 골라서 참고해요. 비밀번호 같은 민감한 정보는 저장하지 않아요.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#7a6450;")
        self.search = QLineEdit()
        self.search.setPlaceholderText("기억 찾기…")
        self.count = QLabel("0개")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.count)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

        self.new_text = QLineEdit()
        self.new_text.setPlaceholderText("새 기억 (예: 아침에는 재즈를 즐겨 듣는다)")
        self.new_text.setMaxLength(300)
        self.add_btn = QPushButton("+ 추가")
        self.edit_btn = QPushButton("수정")
        self.del_btn = QPushButton("삭제")
        bottom = QHBoxLayout()
        bottom.addWidget(self.new_text, 1)
        bottom.addWidget(self.add_btn)
        bottom.addWidget(self.edit_btn)
        bottom.addWidget(self.del_btn)

        self.notice = QLabel("")
        self.notice.setStyleSheet("color:#4e6b2e;")
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addLayout(bottom)
        lay.addWidget(self.notice)

        self._items: list = []
        self.search.textChanged.connect(lambda _t: self._render())
        self.add_btn.clicked.connect(self._add)
        self.new_text.returnPressed.connect(self._add)
        self.edit_btn.clicked.connect(self._edit)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._edit())
        self.del_btn.clicked.connect(self._delete)

    def show_memories(self, items) -> None:
        """items: database.memories.Memory 목록 (최근 수정순)."""
        self._items = list(items)
        self._render()

    def _render(self) -> None:
        q = self.search.text().strip().lower()
        shown = [m for m in self._items if q in m.content.lower()] if q else self._items
        self.table.setRowCount(len(shown))
        for i, m in enumerate(shown):
            cells = [m.content, SOURCE_KO.get(m.source, m.source), m.created_at[:16].replace("T", " "),
                     str(m.use_count), (m.last_used_at or "")[:16].replace("T", " ")]
            for j, c in enumerate(cells):
                item = QTableWidgetItem(c)
                item.setData(Qt.ItemDataRole.UserRole, m.id)
                self.table.setItem(i, j, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.count.setText(f"{len(shown)}개" if not q else f"{len(shown)} / {len(self._items)}개")

    def selected(self) -> tuple[int, str] | None:
        row = self.table.currentRow()
        if row < 0 or self.table.item(row, 0) is None:
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole), item.text()

    def _add(self) -> None:
        text = self.new_text.text().strip()
        if text:
            self.add_requested.emit(text)

    def _edit(self) -> None:
        sel = self.selected()
        if sel:
            self.edit_requested.emit(*sel)

    def _delete(self) -> None:
        sel = self.selected()
        if sel:
            self.delete_requested.emit(*sel)
