"""历史记录：所选时段的性能统计、时间轴曲线、采样明细与清理记录。"""
from __future__ import annotations

import json
from datetime import datetime
from itertools import pairwise

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QHeaderView, QTableWidgetItem, QVBoxLayout, QWidget,
)
from qfluentwidgets import CaptionLabel, ComboBox, FluentIcon as FIF, PushButton

from core import records
from core.sys_stats import fmt_bytes, fmt_rate
from ui.common import Card
from ui.empty_state import EmptyState
from ui.feature_base import FeaturePage, table
from ui.history_chart import LegendItem, TimeChart
from ui.widgets import Dot, ValueLabel, num_font, resolve_color

RANGES = ((1, "最近 1 小时"), (24, "最近 24 小时"), (168, "最近 7 天"))
TABLE_LIMIT = 300
ROW_H = 40
HEAD_H = 38


# ---------------------------------------------------------------- 统计
def _split_bytes(num: float) -> tuple[str, str]:
    text = fmt_bytes(num)
    value, _, unit = text.partition(" ")
    return value, unit


def summarize(rows) -> dict:
    """平均 / 峰值 CPU、内存、GPU，以及按采样间隔积分的累计上传 / 下载。"""
    out = dict(count=len(rows))
    for key, idx in (("cpu", 1), ("mem", 2), ("gpu", 3)):
        vals = [r[idx] for r in rows if r[idx] is not None]
        out[key] = (sum(vals) / len(vals), max(vals)) if vals else None
    up = down = 0.0
    if len(rows) >= 2:
        for a, b in pairwise(rows):
            dt = b[0] - a[0]
            # 后台最长采样间隔为 30 秒，间断期间没有可用于积分的速率。
            if not 0 < dt <= 60:
                continue
            up += (b[4] or 0) * dt
            down += (b[5] or 0) * dt
        out["traffic"] = (up, down)
    else:
        out["traffic"] = None
    return out


def describe_clean(text: str) -> str:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return str(text)
    if not isinstance(data, dict):
        return str(text)
    parts = ["已停止"] if data.get("cancelled") else []
    if "removed_files" in data:
        parts.append(f'删除 {data["removed_files"]} 项')
    skipped = data.get("skipped_files", data.get("skipped", 0))
    if skipped:
        parts.append(f"跳过 {skipped} 项")
    for name, ok in data.get("areas", {}).items():
        parts.append(name + ("成功" if ok else "未完成"))
    parts.extend(str(e) for e in data.get("errors", []))
    if not data.get("is_admin", True):
        parts.append("非管理员运行")
    return "，".join(parts) or "已完成"


def load(hours: int):
    rows = records.samples(hours)
    return rows, records.cleanings(), summarize(rows)


# ---------------------------------------------------------------- 统计块
class StatBlock(QWidget):
    """「标签 / 大数值 + 小单位 / 说明」三行统计块。"""

    def __init__(self, label: str, color: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(Dot(color, 8))
        cap = CaptionLabel(label)
        cap.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        head.addWidget(cap)
        head.addStretch(1)
        lay.addLayout(head)
        self.value = ValueLabel("—", "", 24)
        lay.addWidget(self.value)
        self.note = CaptionLabel("")
        self.note.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        lay.addWidget(self.note)

    def set(self, value: str, unit: str, note: str) -> None:
        self.value.set_value(value, unit)
        self.note.setText(note)


class _VLine(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(1)

    def paintEvent(self, _e) -> None:
        from PySide6.QtGui import QPainter
        p = QPainter(self)
        p.fillRect(self.rect(), resolve_color("BORDER"))
        p.end()


# ---------------------------------------------------------------- 页面
class HistoryPage(FeaturePage):
    SERIES = (("CPU", "CHART_CPU"), ("内存", "CHART_MEM"), ("GPU", "CHART_GPU"))

    def __init__(self, parent=None):
        super().__init__("history", "历史记录",
                         "每 15 秒采样一次，保留最近 7 天的性能数据", parent)
        self.subtitle_label.setWordWrap(True)
        self.rows: list = []
        self.cleanings = []
        self._loading_hours = None
        self._loaded_hours = None
        self._exporting = set()
        self.hours = ComboBox()
        self.hours.addItems([label for _, label in RANGES])
        self.hours.setCurrentIndex(0)
        self.hours.setMinimumWidth(140)
        self.hours.currentIndexChanged.connect(self.refresh)
        self.actions.addWidget(self.hours)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        self.actions.addWidget(self.refresh_btn)
        self.export_btn = PushButton(FIF.SAVE, "导出性能 CSV")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self.export)
        self.actions.addWidget(self.export_btn)
        self._build_stats()
        self._build_chart()
        self._build_tables()

    # ------------------------------------------------------------ 构建
    def _build_stats(self) -> None:
        c = Card(padding=18, spacing=0)
        row = QHBoxLayout()
        row.setSpacing(20)
        self.stat_cpu = StatBlock("CPU 平均", "CHART_CPU")
        self.stat_mem = StatBlock("内存 平均", "CHART_MEM")
        self.stat_gpu = StatBlock("GPU 平均", "CHART_GPU")
        self.stat_down = StatBlock("累计下载", "CHART_NET_DOWN")
        self.stat_up = StatBlock("累计上传", "CHART_NET_UP")
        blocks = (self.stat_cpu, self.stat_mem, self.stat_gpu, self.stat_down, self.stat_up)
        for i, b in enumerate(blocks):
            if i:
                row.addWidget(_VLine())
            row.addWidget(b, 1)
        c.body.addLayout(row)
        self.stats_card = c
        self.vbox.addWidget(c)

    def _build_chart(self) -> None:
        c = Card("性能变化")
        c.hint_label.setWordWrap(True)
        self.chart_card = c
        self.chart = TimeChart()
        self.legends = []
        for i, (label, color) in enumerate(self.SERIES):
            self.chart.add_series(label, color)
            item = LegendItem(label, color)
            item.toggled.connect(lambda on, i=i: self.chart.set_series_visible(i, on))
            c.head_right.addWidget(item)
            self.legends.append(item)
        c.body.addWidget(self.chart)
        self.vbox.addWidget(c)

    def _build_tables(self) -> None:
        c = Card("采样明细", f"最近 {TABLE_LIMIT} 条 · 导出 CSV 包含所选时段全部记录")
        self.perf_card = c
        self.performance = table(["时间", "CPU", "内存", "GPU", "上传", "下载"], 120)
        self._setup_columns(self.performance, [("fixed", 170)] + [("stretch", 0)] * 5,
                            right={1, 2, 3, 4, 5})
        c.body.addWidget(self.performance)
        self.perf_empty = EmptyState("所选时段没有性能记录", "保持 Nebula Monitor 运行，数据会每 15 秒自动记录",
                                     FIF.HISTORY, 150)
        c.body.addWidget(self.perf_empty)
        self.vbox.addWidget(c)

        c = Card("清理记录", "内存释放与垃圾清理的结果")
        self.clean_card = c
        self.export_clean_btn = PushButton(FIF.SAVE, "导出清理 CSV")
        self.export_clean_btn.setEnabled(False)
        self.export_clean_btn.clicked.connect(self.export_clean)
        c.head_right.addWidget(self.export_clean_btn)
        self.clean = table(["时间", "类型", "释放空间", "结果详情"], 120)
        self._setup_columns(self.clean, [("fixed", 150), ("fixed", 120), ("fixed", 110), ("stretch", 0)],
                            right={2})
        self.clean.setTextElideMode(Qt.ElideRight)
        c.body.addWidget(self.clean)
        self.clean_empty = EmptyState("还没有清理记录", "在「清理」或「内存释放」中执行操作后，结果会记录在这里",
                                      FIF.BROOM, 150)
        c.body.addWidget(self.clean_empty)
        self.vbox.addWidget(c)
        self._show_table(self.performance, self.perf_empty, 0, 8)
        self._show_table(self.clean, self.clean_empty, 0, 6)

    @staticmethod
    def _setup_columns(t, modes, right=()):
        head = t.horizontalHeader()
        head.setStretchLastSection(False)
        # 表头内边距与单元格（QTableView::item 左右 16px）一致，右对齐的数值才能和表头对齐。
        # 只设内边距，颜色仍由 Fluent 样式表随主题提供。
        head.setStyleSheet("QHeaderView::section{padding-left:16px;padding-right:16px;}")
        for col, (mode, width) in enumerate(modes):
            if mode == "fixed":
                head.setSectionResizeMode(col, QHeaderView.Fixed)
                t.setColumnWidth(col, width)
            else:
                head.setSectionResizeMode(col, QHeaderView.Stretch)
            item = t.horizontalHeaderItem(col)
            if item is not None:
                align = Qt.AlignRight if col in right else Qt.AlignLeft
                item.setTextAlignment(align | Qt.AlignVCenter)
        t._right_cols = set(right)
        def copy_selected():
            row = t.currentRow()
            if row >= 0:
                text = "\t".join(t.item(row, j).text() for j in range(t.columnCount()))
                QApplication.clipboard().setText(text)
        QShortcut(QKeySequence.Copy, t, copy_selected, context=Qt.WidgetWithChildrenShortcut)
        t.setToolTip("选中一行后按 Ctrl+C 复制")

    @staticmethod
    def _fill(t, rows) -> None:
        right = getattr(t, "_right_cols", set())
        nfont = num_font(13)
        t.setUpdatesEnabled(False)
        try:
            t.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    item = t.item(i, j)
                    if item is not None:
                        if item.text() != str(value):
                            item.setText(str(value))
                            item.setToolTip(str(value))
                        continue
                    item = QTableWidgetItem(str(value))
                    item.setToolTip(str(value))
                    if j in right:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                        item.setFont(nfont)
                    else:
                        item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                    t.setItem(i, j, item)
        finally:
            t.setUpdatesEnabled(True)

    @staticmethod
    def _show_table(t, empty, n: int, max_rows: int) -> None:
        t.setVisible(n > 0)
        empty.setVisible(n == 0)
        if n:
            h = HEAD_H + min(n, max_rows) * ROW_H + 4
            t.setMinimumHeight(h)
            t.setFixedHeight(h)

    # ------------------------------------------------------------ 数据
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()

    def refresh(self, *_):
        if not hasattr(self, "refresh_btn") or self._loading_hours is not None:
            return
        hours, label = RANGES[max(0, self.hours.currentIndex())]
        self._loading_hours = hours
        self.status.setText(f"正在读取{label}的记录…")
        self.export_btn.setEnabled(False)
        self.export_clean_btn.setEnabled(False)
        worker = self.run(lambda: load(hours), self._loaded, self.refresh_btn, on_error=self._load_failed)
        worker.finished.connect(self._refresh_finished)

    def _load_failed(self, _message):
        if self._loading_hours != RANGES[max(0, self.hours.currentIndex())][0]:
            return
        if self._loaded_hours is not None:
            index = next(i for i, (hours, _) in enumerate(RANGES) if hours == self._loaded_hours)
            self._loading_hours = self._loaded_hours
            self.hours.setCurrentIndex(index)
        self.status.setText("读取记录失败，保留上次结果。请稍后刷新。" if self._loaded_hours else
                            "读取记录失败，请稍后刷新。")

    def _refresh_finished(self):
        previous, self._loading_hours = self._loading_hours, None
        if previous != RANGES[max(0, self.hours.currentIndex())][0]:
            self.refresh()
        else:
            self._sync_exports()

    def _loaded(self, result) -> None:
        if self._loading_hours is not None and self._loading_hours != RANGES[max(0, self.hours.currentIndex())][0]:
            return
        self._loaded_hours = RANGES[max(0, self.hours.currentIndex())][0]
        self.status.setText("")
        if len(result) == 3:
            self.rows, cleanings, stats = result
        else:  # 兼容旧格式 (samples, cleanings)
            self.rows, cleanings = result
            stats = summarize(self.rows)
        rows = self.rows
        self._render_stats(stats)
        self.chart.set_data([r[0] for r in rows], [[r[1] for r in rows], [r[2] for r in rows],
                                                   [r[3] for r in rows]])
        for i, item in enumerate(self.legends):
            item.set_available(self.chart.series_has_data(i) or not rows)
        label = RANGES[max(0, self.hours.currentIndex())][1]
        if rows:
            first = datetime.fromtimestamp(rows[0][0]).strftime("%m-%d %H:%M")
            peak = " · 每点取区间峰值" if len(rows) > self.chart.width() / 3 else ""
            self.chart_card.set_hint(f"{label} · {len(rows):,} 个采样 · 自 {first} 起{peak}")
        else:
            self.chart_card.set_hint(label)

        fmt = "%H:%M:%S" if RANGES[max(0, self.hours.currentIndex())][0] <= 1 else "%m-%d %H:%M:%S"
        shown = rows[-TABLE_LIMIT:][::-1]
        pct = lambda v: f"{v:.1f}%" if v is not None else "—"  # noqa: E731
        self._fill(self.performance, [[datetime.fromtimestamp(r[0]).strftime(fmt), pct(r[1]), pct(r[2]),
                                       pct(r[3]), fmt_rate(r[4] or 0), fmt_rate(r[5] or 0)] for r in shown])
        self._show_table(self.performance, self.perf_empty, len(shown), 8)
        self.perf_card.set_hint(f"最近 {min(len(rows), TABLE_LIMIT)} 条（共 {len(rows):,} 条）"
                                "· 导出 CSV 包含所选时段全部记录" if rows else "")

        stamp = lambda t: datetime.fromtimestamp(t).strftime("%m-%d %H:%M:%S")  # noqa: E731
        self._fill(self.clean, [[stamp(r[0]), r[1], fmt_bytes(r[2]), describe_clean(r[3])] for r in cleanings])
        self._show_table(self.clean, self.clean_empty, len(cleanings), 6)
        self.clean_card.set_hint(f"共 {len(cleanings)} 次 · 保留最近 1000 次" if cleanings else "")
        self.cleanings = cleanings
        self._sync_exports()

    def _render_stats(self, s: dict) -> None:
        for block, key in ((self.stat_cpu, "cpu"), (self.stat_mem, "mem"), (self.stat_gpu, "gpu")):
            v = s.get(key)
            if v:
                block.set(f"{v[0]:.1f}", "%", f"峰值 {v[1]:.1f}%")
            else:
                block.set("—", "", "无数据" if s.get("count") else "暂无采样")
        traffic = s.get("traffic")
        if traffic:
            for block, value in ((self.stat_down, traffic[1]), (self.stat_up, traffic[0])):
                num, unit = _split_bytes(value)
                block.set(num, unit, "按采样速率估算")
        else:
            for block in (self.stat_down, self.stat_up):
                block.set("—", "", "暂无采样")

    def _sync_exports(self):
        for button, rows in ((self.export_btn, self.rows), (self.export_clean_btn, self.cleanings)):
            button.setEnabled(bool(rows) and self._loading_hours is None and button not in self._exporting)

    def export(self):
        self._export(self.export_btn, "性能", "performance.csv", self.rows,
                     ["时间", "CPU %", "内存 %", "GPU %", "上传 B/s", "下载 B/s"])

    def export_clean(self):
        self._export(self.export_clean_btn, "清理", "cleanings.csv", self.cleanings,
                     ["时间", "类型", "释放字节数", "结果详情"])

    def _export(self, button, label, filename, rows, headers):
        path, _ = QFileDialog.getSaveFileName(self, f"导出{label}记录", filename, "CSV (*.csv)")
        if path:
            def write():
                def values():
                    for row in rows:
                        stamp = datetime.fromtimestamp(row[0]).isoformat(timespec="seconds")
                        data = [row[1], row[2], describe_clean(row[3])] if label == "清理" else row[1:]
                        yield [stamp, *data]
                records.export_csv(path, headers, values())

            def complete():
                self._exporting.discard(button)
                self._sync_exports()

            self._exporting.add(button)
            self._sync_exports()
            worker = self.run(write, lambda _: self.status.setText(f"已导出 {len(rows):,} 条{label}记录至 {path}"))
            worker.finished.connect(complete)

    def can_release(self) -> bool:
        return not any(w.isRunning() for w in self._tasks)

    def shutdown(self) -> None:
        pass
