"""讲者管理窗口：完整名单、直接编辑、调整顺序。

主持台右侧的清单区只有三百多像素宽，人一多就只能看到一两行。这里给一个
独立窗口，把全部讲者铺成表格：姓名、课题、配额都能直接改，顺序用上移 /
下移调整，当前讲者一眼能看出来。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from core.timer_engine import Speaker, fmt

QSS = """
QDialog { background:#0E1015; }
QLabel { color:#C6D2E1; font:12px "Microsoft YaHei UI"; }
QLabel#hint { color:#7C8998; }
QTableWidget {
    background:#141922; alternate-background-color:#171D26; color:#EFF4FA;
    border:1px solid #26313F; gridline-color:#202834; font:12px "Microsoft YaHei UI";
}
QHeaderView::section {
    background:#1A2230; color:#8FA1B7; border:0; border-right:1px solid #26313F;
    padding:7px 6px; font:11px "Microsoft YaHei UI";
}
QTableWidget::item:selected { background:#1F3A52; color:#FFFFFF; }
QPushButton {
    color:#D8E2EE; background:#222D3C; border:1px solid #33465B; border-radius:7px;
    padding:7px 14px; font:12px "Microsoft YaHei UI";
}
QPushButton:hover { background:#2C3A4C; }
QPushButton#primary { color:#06231A; background:#38D39F; border:0; font-weight:700; }
QPushButton#primary:hover { background:#48E2AF; }
QPushButton#danger { color:#F0C9CC; background:#3A2126; border:1px solid #5E2B33; }
QPushButton#danger:hover { background:#4A272E; }
QSpinBox {
    color:#EFF4FA; background:#1B232E; border:1px solid #33465B; border-radius:5px;
    padding:2px 6px; font:12px "Microsoft YaHei UI";
}
"""


class SpeakerDialog(QDialog):
    """完整讲者名单；改动即时写回引擎，关掉窗口后主持台立刻刷新。"""

    changed = Signal()

    def __init__(self, parent, engine) -> None:
        super().__init__(parent)
        self.engine = engine
        self._loading = False
        self.setWindowTitle("讲者管理")
        self.setStyleSheet(QSS)
        self.resize(760, 520)
        self.setMinimumSize(620, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("讲者清单")
        title.setStyleSheet('color:#EFF4FA;font:700 16px "Microsoft YaHei UI";')
        head.addWidget(title)
        head.addStretch(1)
        self.lbl_sum = QLabel("")
        self.lbl_sum.setObjectName("hint")
        head.addWidget(self.lbl_sum)
        root.addLayout(head)

        hint = QLabel("双击「姓名」「课题」可直接改；配额填 0 表示跟随本场时长；双击行号或按「设为当前」切换讲者。")
        hint.setObjectName("hint")
        root.addWidget(hint)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "姓名", "课题 / 主题", "配额", "状态"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked
            | QAbstractItemView.EditKeyPressed
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(3, 108)
        self.table.setColumnWidth(4, 92)
        self.table.cellChanged.connect(self._on_cell_changed)
        self.table.doubleClicked.connect(self._on_double_click)
        root.addWidget(self.table, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        add = QPushButton("新增讲者")
        add.setObjectName("primary")
        add.clicked.connect(self._add)
        row.addWidget(add)
        up = QPushButton("上移")
        up.clicked.connect(lambda: self._move(-1))
        row.addWidget(up)
        down = QPushButton("下移")
        down.clicked.connect(lambda: self._move(1))
        row.addWidget(down)
        current = QPushButton("设为当前")
        current.clicked.connect(self._make_current)
        row.addWidget(current)
        remove = QPushButton("删除")
        remove.setObjectName("danger")
        remove.clicked.connect(self._remove)
        row.addWidget(remove)
        row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        root.addLayout(row)

        self.reload()

    # ------------------------------------------------------------ 表格

    def reload(self) -> None:
        self._loading = True
        speakers = self.engine.speakers
        self.table.setRowCount(len(speakers))
        for i, sp in enumerate(speakers):
            index_item = QTableWidgetItem(f"{i + 1:02d}")
            index_item.setTextAlignment(Qt.AlignCenter)
            index_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(i, 0, index_item)

            name_item = QTableWidgetItem(sp.name)
            self.table.setItem(i, 1, name_item)

            title_item = QTableWidgetItem(sp.title or "")
            self.table.setItem(i, 2, title_item)

            spin = QSpinBox()
            spin.setRange(0, 600)
            spin.setSpecialValueText("跟随本场")
            spin.setSuffix(" 分")
            spin.setValue(int(sp.minutes))
            spin.setToolTip("0 = 跟随本场时长；填数字表示这位单独用这么多分钟")
            spin.valueChanged.connect(lambda value, row=i: self._on_quota(row, value))
            self.table.setCellWidget(i, 3, spin)

            state = "已完成" if sp.done else ("进行中" if i == self.engine.index else "")
            state_item = QTableWidgetItem(state)
            state_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if i == self.engine.index and not sp.done:
                state_item.setForeground(Qt.GlobalColor.green)
            self.table.setItem(i, 4, state_item)

        if 0 <= self.engine.index < len(speakers):
            self.table.selectRow(self.engine.index)
        self._loading = False
        self._update_sum()

    def _update_sum(self) -> None:
        speakers = self.engine.speakers
        solo = sum(1 for sp in speakers if sp.minutes > 0)
        total = sum(self.engine.quota_of(sp) for sp in speakers)
        self.lbl_sum.setText(f"{len(speakers)} 位 · 单独配额 {solo} 位 · 合计 {fmt(total)}")

    def _row(self) -> int:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else -1

    def _on_cell_changed(self, row: int, column: int) -> None:
        if self._loading or not (0 <= row < len(self.engine.speakers)):
            return
        sp = self.engine.speakers[row]
        if column == 1:
            name = self.table.item(row, 1).text().strip()
            if not name:
                self._loading = True
                self.table.item(row, 1).setText(sp.name)
                self._loading = False
                return
            sp.name = name
        elif column == 2:
            sp.title = self.table.item(row, 2).text().strip()
        else:
            return
        self.changed.emit()

    def _on_quota(self, row: int, value: int) -> None:
        if self._loading or not (0 <= row < len(self.engine.speakers)):
            return
        self.engine.speakers[row].minutes = float(value)
        self._update_sum()
        self.changed.emit()

    def _on_double_click(self, index) -> None:
        if index.column() == 0:
            self._make_current()

    # ------------------------------------------------------------ 操作

    def _add(self) -> None:
        self.engine.speakers.append(Speaker("新讲者", "", 0))
        self.reload()
        row = len(self.engine.speakers) - 1
        self.table.selectRow(row)
        self.table.editItem(self.table.item(row, 1))
        self.changed.emit()

    def _move(self, delta: int) -> None:
        row = self._row()
        target = row + delta
        if row < 0 or not (0 <= target < len(self.engine.speakers)):
            return
        speakers = self.engine.speakers
        speakers[row], speakers[target] = speakers[target], speakers[row]
        # 当前讲者跟着他自己的顺序走，不要因为换位置而换了人
        if self.engine.index == row:
            self.engine.index = target
        elif self.engine.index == target:
            self.engine.index = row
        self.reload()
        self.table.selectRow(target)
        self.changed.emit()

    def _remove(self) -> None:
        row = self._row()
        if row < 0:
            return
        speakers = self.engine.speakers
        name = speakers[row].name
        speakers.pop(row)
        if self.engine.index > row:
            self.engine.index -= 1
        self.engine.index = min(self.engine.index, max(0, len(speakers) - 1))
        self.reload()
        self.reload_hint(name)
        self.changed.emit()

    def reload_hint(self, name: str) -> None:
        self.lbl_sum.setText(f"已删除「{name}」 · {len(self.engine.speakers)} 位")

    def _make_current(self) -> None:
        row = self._row()
        if row < 0:
            return
        self.engine.go(row)
        self.reload()
        self.changed.emit()
