"""进程页：搜索、排序、自绘占用条、结束进程。

性能要点：CPU 占用条用 QStyledItemDelegate 绘制，不为每行创建控件；
进程枚举在后台线程执行（Windows 上取内存/CPU 需要逐个 OpenProcess，主线程做会卡）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QTimer, QThread, Signal
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QHBoxLayout, QPushButton, QComboBox, QLineEdit, QMessageBox,
    QHeaderView, QStyledItemDelegate, QStyle,
)

import psutil

from ui import theme
from ui.widgets import make_card
from core import processes

_PROTECTED = {
    "system", "system idle process", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "smss.exe",
}


class _LoadWorker(QThread):
    done = Signal(list)

    def __init__(self, sort_by: str, limit: int = 80, parent=None):
        super().__init__(parent)
        self._sort = sort_by
        self._limit = limit

    def run(self) -> None:
        try:
            self.done.emit(processes.list_processes(sort_by=self._sort, limit=self._limit))
        except Exception:  # noqa: BLE001
            self.done.emit([])


class _BarDelegate(QStyledItemDelegate):
    """在单元格内绘制占用条。"""

    def paint(self, painter: QPainter, option, index) -> None:
        value = index.data(Qt.UserRole)
        if value is None:
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        r = option.rect.adjusted(10, 0, -8, 0)
        th = 6
        y = r.center().y() - th / 2 + 3
        track_w = r.width() - 44

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.TRACK))
        painter.drawRoundedRect(QRectF(r.left(), y, track_w, th), 3, 3)

        color = QColor(theme.status_color(float(value)))
        fill_w = track_w * max(0.0, min(100.0, float(value))) / 100.0
        if fill_w > 1:
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(r.left(), y, max(fill_w, th), th), 3, 3)

        painter.setPen(QPen(QColor(theme.TEXT_SUB)))
        f = painter.font()
        f.setPointSizeF(8.6)
        painter.setFont(f)
        painter.drawText(
            QRectF(r.left() + track_w + 6, r.top(), 40, r.height()),
            Qt.AlignRight | Qt.AlignVCenter,
            f"{float(value):.0f}%",
        )
        painter.restore()


class ProcessPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(12)

        card, lay = make_card()

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索进程名…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        bar.addWidget(self.search, 1)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("按内存排序", "memory")
        self.sort_combo.addItem("按 CPU 排序", "cpu")
        self.sort_combo.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.sort_combo)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        bar.addWidget(self.refresh_btn)

        self.kill_btn = QPushButton("结束进程")
        self.kill_btn.setObjectName("Danger")
        self.kill_btn.clicked.connect(self._kill_selected)
        bar.addWidget(self.kill_btn)
        lay.addLayout(bar)

        self.summary = QLabel("")
        self.summary.setObjectName("Faint")
        self.summary.setStyleSheet("background: transparent;")
        lay.addWidget(self.summary)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["进程名", "PID", "CPU", "内存"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        self.table.horizontalHeaderItem(0).setTextAlignment(
            Qt.AlignLeft | Qt.AlignVCenter
        )
        self.table.horizontalHeaderItem(0).setText("  进程名")
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(2, 150)
        self.table.setColumnWidth(3, 100)
        self.table.setItemDelegateForColumn(2, _BarDelegate(self.table))
        lay.addWidget(self.table, 1)

        root.addWidget(card, 1)

        self._rows: list = []
        self._visible: list = []
        self._worker = None
        self._pending = False

        self._auto = QTimer(self)
        self._auto.setInterval(2500)
        self._auto.timeout.connect(self.refresh)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # 首帧先建 CPU 基线，随后再取值，避免整列 0%
        QTimer.singleShot(700, self.refresh)
        self._auto.start()

    def hideEvent(self, event) -> None:
        self._auto.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        if not self.isVisible():
            return
        if self._worker is not None and self._worker.isRunning():
            self._pending = True
            return
        self.summary.setText("正在读取进程…")
        self._worker = _LoadWorker(self.sort_combo.currentData(), 80, self)
        self._worker.done.connect(self._on_rows)
        self._worker.start()

    def _on_rows(self, rows: list) -> None:
        self._rows = rows
        self.summary.setText(f"显示占用最高的 {len(self._rows)} 个进程")
        self._apply_filter()
        self._worker = None
        if self._pending:
            self._pending = False
            self.refresh()

    def _apply_filter(self) -> None:
        key = self.search.text().strip().lower()
        self._visible = (
            [r for r in self._rows if key in r.name.lower()] if key else self._rows
        )
        self._fill(self._visible)

    def _fill(self, rows) -> None:
        n = len(rows)
        if self.table.rowCount() != n:
            self.table.setRowCount(n)

        for i, r in enumerate(rows):
            item = self.table.item(i, 0)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(i, 0, item)
            item.setText(r.name)
            item.setToolTip(f"{r.name}\nPID {r.pid}")

            pid = self.table.item(i, 1)
            if pid is None:
                pid = QTableWidgetItem()
                pid.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, 1, pid)
            pid.setText(str(r.pid))

            cpu = self.table.item(i, 2)
            if cpu is None:
                cpu = QTableWidgetItem()
                cpu.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, 2, cpu)
            cpu.setData(Qt.UserRole, r.cpu_percent)
            cpu.setText("")

            mem = self.table.item(i, 3)
            if mem is None:
                mem = QTableWidgetItem()
                mem.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, 3, mem)
            mem.setText(r.memory_str)

    def _kill_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._visible):
            QMessageBox.information(self, "提示", "请先选择一个进程。")
            return
        r = self._visible[row]
        if r.name.lower() in _PROTECTED:
            QMessageBox.warning(self, "无法结束", "系统关键进程受保护，不能结束。")
            return
        confirm = QMessageBox.question(
            self, "确认结束进程",
            f"确定结束「{r.name}」（PID {r.pid}）吗？\n未保存的数据可能丢失。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        try:
            psutil.Process(r.pid).terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            QMessageBox.warning(
                self, "操作失败", f"无法结束该进程：{exc.__class__.__name__}"
            )
        self.refresh()
