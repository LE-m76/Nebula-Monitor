"""进程管理：概要卡片 + 搜索 / 排序工具栏 + Fluent 表格（图标、内嵌占用条、右键菜单）。

性能要点
--------
- 进程枚举与 exe 路径读取都在后台线程完成（Windows 上逐个 OpenProcess，主线程做会卡）；
  exe 路径按 (pid, 名称) 缓存，图标按路径缓存，只有新进程才会产生额外开销。
- 表格单元格复用：刷新时原地更新 QTableWidgetItem，不重建；占用条由委托绘制，
  不为每行创建控件。
- 自动刷新（2.5 s）只在页面可见时运行；刷新前后保持选中行与滚动位置。
"""
from __future__ import annotations

import os
import subprocess
import time

import psutil
from PySide6.QtCore import Qt, QTimer, QRectF, QSize, QFileInfo, QPoint
from PySide6.QtGui import QPainter, QColor, QIcon, QPalette, QFontMetricsF
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QFileIconProvider, QApplication,
    QStyleOptionViewItem,
)
from qfluentwidgets import (
    SimpleCardWidget, CaptionLabel, BodyLabel, IconWidget,
    SearchLineEdit, SegmentedWidget, PushButton, TableWidget, RoundMenu, Action,
    MessageBox, IndeterminateProgressRing, FluentIcon as FIF,
)
from qfluentwidgets.components.widgets.table_view import TableItemDelegate

from core import processes
from core.sys_stats import fmt_bytes
from ui.common import BasePage, TaskWorker, notify
from ui.widgets import ValueLabel, ElidedCaptionLabel, resolve_color, num_font, ui_font

_PROTECTED = {
    "system", "system idle process", "registry", "memory compression",
    "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "smss.exe", "svchost.exe", "dwm.exe", "fontdrvhost.exe", "lsaiso.exe",
}
_SUB = (QColor("#5B6779"), QColor("#AAB4C3"))
_FAINT = (QColor("#8F9BAD"), QColor("#7D8797"))

COL_NAME, COL_PID, COL_CPU, COL_MEM = range(4)
ROLE_PID = Qt.UserRole + 1
ROLE_VALUE = Qt.UserRole + 2      # 占用条比例（0–100）
ROLE_TEXT = Qt.UserRole + 3       # 占用条右侧文字


# ---------------------------------------------------------------- 后台采集
def _collect(exe_cache: dict) -> dict:
    """后台线程：取全部进程 + exe 路径。exe_cache: {(pid, name): path}。"""
    rows = processes.list_processes(sort_by="memory", limit=100000)
    alive = set()
    paths: dict[int, str] = {}
    for r in rows:
        key = (r.pid, r.name)
        alive.add(key)
        path = exe_cache.get(key)
        if path is None:
            path = ""
            if r.pid > 4:
                try:
                    path = psutil.Process(r.pid).exe() or ""
                except (psutil.Error, OSError):
                    path = ""
            exe_cache[key] = path
        paths[r.pid] = path
    for key in list(exe_cache):
        if key not in alive:
            del exe_cache[key]
    try:
        mem_total = psutil.virtual_memory().total
    except Exception:  # noqa: BLE001
        mem_total = 0
    return {"rows": rows, "paths": paths, "mem_total": mem_total, "t": time.time()}


# ---------------------------------------------------------------- 委托
class _ProcDelegate(TableItemDelegate):
    """在 CPU / 内存列绘制「圆角占用条 + 右对齐数值」。"""

    BAR_W = 64

    def __init__(self, parent):
        super().__init__(parent)
        self._font = num_font(13)
        self._name_font = ui_font(13)
        self._path_font = ui_font(12)

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        if index.column() == COL_PID:
            c = resolve_color("TEXT_SUB")
            option.palette.setColor(QPalette.Text, c)
            option.palette.setColor(QPalette.HighlightedText, c)
        elif index.column() == COL_NAME:
            # 名称列由 _paint_name 自绘（图标 + 名称 + 淡色路径）
            option.text = ""
            option.icon = QIcon()
            option.features &= ~QStyleOptionViewItem.HasDecoration

    def _paint_name(self, painter: QPainter, option, index) -> None:
        name = index.data(Qt.DisplayRole) or ""
        path = index.data(Qt.UserRole) or ""
        icon = index.data(Qt.DecorationRole)
        r = QRectF(option.rect)
        painter.save()
        x = r.left() + 16
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(painter, int(x), int(r.center().y() - 10), 20, 20)
        x += 30
        painter.setFont(self._name_font)
        fm = QFontMetricsF(self._name_font)
        avail = r.right() - x - 12
        shown = fm.elidedText(name, Qt.ElideRight, avail)
        painter.setPen(resolve_color("TEXT"))
        painter.drawText(QRectF(x, r.top(), avail, r.height()),
                         Qt.AlignLeft | Qt.AlignVCenter, shown)
        x += max(fm.horizontalAdvance(shown) + 14, 190.0)   # 路径对齐到同一列
        rest = r.right() - x - 12
        if path and rest > 60 and shown == name:
            painter.setFont(self._path_font)
            fp = QFontMetricsF(self._path_font)
            painter.setPen(resolve_color("TEXT_FAINT"))
            painter.drawText(QRectF(x, r.top(), rest, r.height()),
                             Qt.AlignLeft | Qt.AlignVCenter,
                             fp.elidedText(path, Qt.ElideMiddle, rest))
        painter.restore()

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        col = index.column()
        if col == COL_NAME:
            self._paint_name(painter, option, index)
            return
        if col not in (COL_CPU, COL_MEM):
            return
        value = index.data(ROLE_VALUE)
        text = index.data(ROLE_TEXT) or ""
        if value is None:
            return
        value = max(0.0, min(100.0, float(value)))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        right_pad = 24 if col == COL_MEM else 16     # 末列给悬浮滚动条留位
        r = QRectF(option.rect).adjusted(14, 0, -right_pad, 0)
        th = 6.0
        y = r.center().y() - th / 2
        bar = QRectF(r.left(), y, self.BAR_W, th)
        painter.setPen(Qt.NoPen)
        painter.setBrush(resolve_color("TRACK"))
        painter.drawRoundedRect(bar, th / 2, th / 2)
        if value > 0.05:
            if col == COL_CPU:
                spec = "RED" if value >= 50 else "AMBER" if value >= 20 else "CHART_CPU"
            else:
                spec = "RED" if value >= 30 else "AMBER" if value >= 15 else "CHART_MEM"
            fw = max(th, self.BAR_W * value / 100.0)
            painter.setBrush(resolve_color(spec))
            painter.drawRoundedRect(QRectF(bar.left(), y, fw, th), th / 2, th / 2)
        painter.setFont(self._font)
        painter.setPen(resolve_color("TEXT"))
        painter.drawText(QRectF(bar.right() + 8, option.rect.top(),
                                r.right() - bar.right() - 8, option.rect.height()),
                         Qt.AlignRight | Qt.AlignVCenter, text)
        painter.restore()


# ---------------------------------------------------------------- 小部件
class _SummaryCard(SimpleCardWidget):
    def __init__(self, title: str, icon, unit: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)
        badge = _IconBadge(icon)
        lay.addWidget(badge, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(1)
        t = CaptionLabel(title)
        t.setTextColor(*_SUB)
        col.addWidget(t)
        self.value = ValueLabel("—", unit, size=24)
        col.addWidget(self.value)
        self.sub = ElidedCaptionLabel("")
        self.sub.setTextColor(*_FAINT)
        col.addWidget(self.sub)
        lay.addLayout(col, 1)


class _IconBadge(QWidget):
    """强调色浅底圆角方块 + 图标。"""

    def __init__(self, icon, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 40)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 11, 11, 11)
        iw = IconWidget(icon)
        iw.setFixedSize(18, 18)
        lay.addWidget(iw)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color("PRIMARY", 30))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        p.end()


class _Overlay(QWidget):
    """表格上方的加载 / 空状态提示（不拦截鼠标）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 60, 0, 0)
        lay.setSpacing(10)
        lay.addStretch(1)
        self.ring = IndeterminateProgressRing()
        self.ring.setFixedSize(36, 36)
        self.ring.setStrokeWidth(3)
        lay.addWidget(self.ring, 0, Qt.AlignHCenter)
        self.icon = IconWidget(FIF.SEARCH)
        self.icon.setFixedSize(32, 32)
        lay.addWidget(self.icon, 0, Qt.AlignHCenter)
        self.title = BodyLabel("")
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title, 0, Qt.AlignHCenter)
        self.hint = CaptionLabel("")
        self.hint.setTextColor(*_FAINT)
        self.hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.hint, 0, Qt.AlignHCenter)
        lay.addStretch(2)

    def show_loading(self) -> None:
        self.ring.show()
        self.ring.start()
        self.icon.hide()
        self.title.setText("正在读取进程列表…")
        self.hint.setText("首次读取需要几秒钟")
        self.show()

    def show_empty(self, keyword: str) -> None:
        self.ring.stop()
        self.ring.hide()
        self.icon.show()
        self.title.setText(f"没有找到与「{keyword}」匹配的进程")
        self.hint.setText("试试其他名称，或输入 PID 搜索")
        self.show()

    def hide_all(self) -> None:
        self.ring.stop()
        self.hide()


# ---------------------------------------------------------------- 页面
class ProcessPage(BasePage):
    REFRESH_MS = 2500

    def __init__(self, parent=None):
        super().__init__("processPage", "进程管理",
                         "查看正在运行的进程，右键可结束进程或打开文件位置", parent)
        self._rows: list = []
        self._paths: dict[int, str] = {}
        self._exe_cache: dict = {}
        self._icon_cache: dict[str, QIcon] = {}
        self._icon_provider = QFileIconProvider()
        self._fallback_icon = FIF.APPLICATION.icon()
        self._mem_total = 0
        self._sys_cpu: float | None = None
        self._sys_mem = None
        self._sort = "memory"
        self._worker: TaskWorker | None = None
        self._loaded = False
        self._own_pid = os.getpid()

        self._build_summary()
        self._build_toolbar()
        self._build_table()

        self._timer = QTimer(self)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(160)
        self._filter_timer.timeout.connect(self._populate)

    # ---------------- 构建
    def _build_summary(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        self.c_count = _SummaryCard("进程总数", FIF.APPLICATION, "个")
        self.c_cpu = _SummaryCard("总 CPU 占用", FIF.SPEED_HIGH, "%")
        self.c_mem = _SummaryCard("总内存占用", FIF.TILES, "GB")
        for c in (self.c_count, self.c_cpu, self.c_mem):
            row.addWidget(c, 1)
        self.vbox.addLayout(row)

    def _build_toolbar(self) -> None:
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("搜索进程名称或 PID")
        self.search.setFixedWidth(280)
        self.search.textChanged.connect(lambda _t: self._filter_timer.start())
        bar.addWidget(self.search)

        sort_lab = CaptionLabel("排序")
        sort_lab.setTextColor(*_SUB)
        bar.addSpacing(6)
        bar.addWidget(sort_lab)
        self.seg = SegmentedWidget()
        for key, text in (("memory", "内存"), ("cpu", "CPU"), ("name", "名称")):
            self.seg.addItem(key, text, onClick=lambda k=key: self._set_sort(k))
        self.seg.setCurrentItem("memory")
        self.seg.setFixedWidth(200)
        bar.addWidget(self.seg)
        bar.addStretch(1)

        self.count_label = CaptionLabel("")
        self.count_label.setTextColor(*_FAINT)
        bar.addWidget(self.count_label)
        bar.addSpacing(4)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        bar.addWidget(self.refresh_btn)
        self.vbox.addLayout(bar)

    def _build_table(self) -> None:
        self.table_box = QWidget()
        grid = QGridLayout(self.table_box)
        grid.setContentsMargins(0, 0, 0, 0)

        t = TableWidget()
        self.table = t
        t.setItemDelegate(_ProcDelegate(t))
        t.setColumnCount(4)
        t.setHorizontalHeaderLabels(["进程", "PID", "CPU", "内存　"])
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(40)
        t.setBorderVisible(True)
        t.setBorderRadius(8)
        t.setWordWrap(False)
        t.setAlternatingRowColors(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setIconSize(QSize(20, 20))
        t.setTextElideMode(Qt.ElideRight)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        h = t.horizontalHeader()
        h.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        for col, w in ((COL_PID, 96), (COL_CPU, 170), (COL_MEM, 190)):
            h.setSectionResizeMode(col, QHeaderView.Fixed)
            t.setColumnWidth(col, w)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col in (COL_PID, COL_CPU, COL_MEM):
            hi = t.horizontalHeaderItem(col)
            hi.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.setMinimumHeight(38)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._show_menu)
        t.setMinimumHeight(360)
        grid.addWidget(t, 0, 0)

        self.overlay = _Overlay()
        grid.addWidget(self.overlay, 0, 0)
        self.overlay.show_loading()

        self._num_font = num_font(13)
        self.vbox.addWidget(self.table_box)

    # ---------------- 可见性 / 尺寸
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._fit_table()
        if not self._timer.isActive():
            self._timer.start()
        self.refresh()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self._timer.stop()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit_table()

    def _fit_table(self) -> None:
        """让表格填满页面剩余高度，避免页面与表格双重滚动。"""
        top = self.table_box.mapTo(self.view, QPoint(0, 0)).y()
        avail = self.viewport().height() - top - 28
        h = max(360, avail)
        if self.table.minimumHeight() != h:
            self.table.setMinimumHeight(h)
            self.table.setMaximumHeight(h)

    # ---------------- 数据
    def update_data(self, data: dict) -> None:
        cpu = data.get("cpu")
        mem = data.get("mem")
        if cpu is not None:
            self._sys_cpu = float(cpu.percent)
        if mem is not None:
            self._sys_mem = mem
            self._mem_total = mem.total_bytes or self._mem_total
        self._update_summary()

    def refresh(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        w = TaskWorker(_collect, self._exe_cache)
        w.done.connect(self._on_loaded)
        w.failed.connect(self._on_failed)
        w.finished.connect(lambda: self.refresh_btn.setEnabled(True))
        self._worker = w
        w.start()

    def _on_failed(self, msg: str) -> None:
        if not self._loaded:
            self.overlay.show_empty("")
            self.overlay.title.setText("读取进程列表失败")
            self.overlay.hint.setText(msg)

    def _on_loaded(self, result: dict) -> None:
        first = not self._loaded
        self._loaded = True
        self._rows = result["rows"]
        self._paths = result["paths"]
        if result.get("mem_total"):
            self._mem_total = self._mem_total or result["mem_total"]
        self._populate()
        self._update_summary()
        if first:
            # 第一次采集只建立了 CPU 基线（全部为 0），稍后再取一次得到真实读数
            QTimer.singleShot(900, self.refresh)

    def _set_sort(self, key: str) -> None:
        if key != self._sort:
            self._sort = key
            self._populate()
            self.table.scrollToTop()

    def _sorted_filtered(self) -> list:
        kw = self.search.text().strip().lower()
        rows = self._rows
        if kw:
            rows = [r for r in rows if kw in r.name.lower() or kw in str(r.pid)]
        if self._sort == "cpu":
            # 「System Idle Process」代表空闲时间而非真实负载，放到最后
            return sorted(rows, key=lambda r: (r.pid == 0, -r.cpu_percent, -r.memory_bytes))
        if self._sort == "name":
            return sorted(rows, key=lambda r: (r.name.lower(), r.pid))
        return sorted(rows, key=lambda r: -r.memory_bytes)

    ICON_CACHE_LIMIT = 160

    def _icon_for(self, path: str) -> QIcon:
        if not path:
            return self._fallback_icon
        icon = self._icon_cache.pop(path, None)
        if icon is None:
            try:
                icon = self._icon_provider.icon(QFileInfo(path))
            except Exception:  # noqa: BLE001
                icon = QIcon()
            if icon.isNull():
                icon = self._fallback_icon
        self._icon_cache[path] = icon          # 重新插入到末尾，形成 LRU 顺序
        if len(self._icon_cache) > self.ICON_CACHE_LIMIT:
            for key in list(self._icon_cache)[: len(self._icon_cache) - self.ICON_CACHE_LIMIT]:
                del self._icon_cache[key]
        return icon

    def _populate(self) -> None:
        if not self._loaded:
            return
        t = self.table
        rows = self._sorted_filtered()
        sel_pid = self._selected_pid()
        scroll = t.verticalScrollBar().value()
        mem_total = self._mem_total or 1

        t.setUpdatesEnabled(False)
        t.blockSignals(True)
        try:
            t.setRowCount(len(rows))
            sel_row = -1
            for i, r in enumerate(rows):
                path = self._paths.get(r.pid, "")
                name_it = self._item(i, COL_NAME)
                if name_it.text() != r.name:
                    name_it.setText(r.name)
                if name_it.data(ROLE_PID) != r.pid or name_it.data(Qt.UserRole) != path:
                    name_it.setIcon(self._icon_for(path))
                    name_it.setData(Qt.UserRole, path)
                name_it.setData(ROLE_PID, r.pid)
                name_it.setToolTip(path or r.name)

                pid_it = self._item(i, COL_PID)
                pid_it.setText(str(r.pid))
                cpu_it = self._item(i, COL_CPU)
                cpu_it.setData(ROLE_VALUE, r.cpu_percent)
                cpu_it.setData(ROLE_TEXT, f"{r.cpu_percent:.1f}%")
                mem_it = self._item(i, COL_MEM)
                mem_it.setData(ROLE_VALUE, r.memory_bytes / mem_total * 100.0)
                mem_it.setData(ROLE_TEXT, fmt_bytes(r.memory_bytes))
                if r.pid == sel_pid:
                    sel_row = i
        finally:
            t.blockSignals(False)
            t.setUpdatesEnabled(True)

        if sel_row >= 0:
            t.selectRow(sel_row)
        else:
            t.clearSelection()
        t.verticalScrollBar().setValue(scroll)

        kw = self.search.text().strip()
        if not rows and kw:
            self.overlay.show_empty(kw)
        else:
            self.overlay.hide_all()
        total = len(self._rows)
        txt = (f"显示 {len(rows)} / {total} 个进程" if kw else f"共 {total} 个进程")
        self.count_label.setText(txt + "　·　每 2.5 秒刷新")

    def _item(self, row: int, col: int) -> QTableWidgetItem:
        it = self.table.item(row, col)
        if it is None:
            it = QTableWidgetItem()
            if col == COL_PID:
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                it.setFont(self._num_font)
            elif col == COL_NAME:
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.table.setItem(row, col, it)
        return it

    def _update_summary(self) -> None:
        rows = self._rows
        if rows:
            self.c_count.value.set_value(str(len(rows)))
            names = {r.name.lower() for r in rows}
            self.c_count.sub.setText(f"{len(names)} 个不同程序")
        cpu = self._sys_cpu
        if cpu is None and rows:
            cpu = min(100.0, sum(r.cpu_percent for r in rows))
        if cpu is not None:
            self.c_cpu.value.set_value(f"{cpu:.0f}")
        if rows:
            real = [r for r in rows if r.pid > 0] or rows
            top = max(real, key=lambda r: r.cpu_percent)
            if top.cpu_percent >= 0.1:
                self.c_cpu.sub.setText(f"最高：{top.name}　{top.cpu_percent:.1f}%")
            else:
                self.c_cpu.sub.setText("各进程占用均较低")
        mem = self._sys_mem
        if mem is not None:
            self.c_mem.value.set_value(f"{mem.used_bytes / 1024 ** 3:.1f}")
        elif rows:
            used = sum(r.memory_bytes for r in rows)
            self.c_mem.value.set_value(f"{used / 1024 ** 3:.1f}")
        if rows:
            top = max(rows, key=lambda r: r.memory_bytes)
            pct = f"已用 {mem.percent:.0f}%　·　" if mem is not None else ""
            self.c_mem.sub.setText(f"{pct}最高：{top.name}　{fmt_bytes(top.memory_bytes)}")

    # ---------------- 右键菜单与操作
    def _selected_pid(self) -> int | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        it = self.table.item(rows[0].row(), COL_NAME)
        return it.data(ROLE_PID) if it is not None else None

    def _show_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        self.table.selectRow(idx.row())
        it = self.table.item(idx.row(), COL_NAME)
        pid = it.data(ROLE_PID)
        name = it.text()
        path = it.data(Qt.UserRole) or ""

        menu = RoundMenu(parent=self)
        a_kill = Action(FIF.CLOSE, "结束进程", triggered=lambda: self._end_process(pid, name))
        a_open = Action(FIF.FOLDER, "打开文件位置", triggered=lambda: self._open_location(path))
        a_open.setEnabled(bool(path))
        menu.addAction(a_kill)
        menu.addAction(a_open)
        menu.addAction(Action(FIF.INFO, "进程详情", triggered=lambda:self._details(pid)))
        menu.addSeparator()
        menu.addAction(Action(FIF.COPY, "复制 PID",
                              triggered=lambda: self._copy(str(pid), "PID")))
        menu.addAction(Action(FIF.COPY, "复制名称",
                              triggered=lambda: self._copy(name, "名称")))
        if path:
            menu.addAction(Action(FIF.COPY, "复制路径",
                                  triggered=lambda: self._copy(path, "路径")))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _copy(self, text: str, what: str) -> None:
        QApplication.clipboard().setText(text)
        notify(self, "success", f"已复制{what}", text, duration=1600)

    def _details(self,pid):
        from datetime import datetime
        def collect():
            p = psutil.Process(pid)
            with p.oneshot():
                started = p.create_time()
                fields = [("名称",p.name()),("PID",str(pid)),("路径",p.exe()),
                          ("命令行",__import__('subprocess').list2cmdline(p.cmdline())),
                          ("启动时间",datetime.fromtimestamp(started).strftime('%Y-%m-%d %H:%M:%S')),
                          ("运行时长",str(__import__('datetime').timedelta(seconds=int(time.time()-started))))]
            return '\n\n'.join(f'{k}：{v}' for k,v in fields)
        w = TaskWorker(collect)
        if not hasattr(self,'_detail_workers'):
            self._detail_workers = []
        self._detail_workers.append(w)
        w.done.connect(lambda text:MessageBox('进程详情',text,self.window()).exec())
        w.failed.connect(lambda msg:notify(self,'error','无法读取进程详情',msg))
        w.finished.connect(lambda:self._detail_workers.remove(w))
        w.start()

    def _open_location(self, path: str) -> None:
        if not path or not os.path.exists(path):
            notify(self, "warning", "无法打开文件位置", "无法获取该进程的程序路径。")
            return
        try:
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        except OSError as exc:
            notify(self, "error", "打开失败", str(exc))

    def _end_process(self, pid: int, name: str) -> None:
        if pid is None:
            return
        if name.lower() in _PROTECTED or pid in (0, 4):
            notify(self, "warning", "已拒绝操作",
                   f"「{name}」是系统关键进程，结束它可能导致系统不稳定或蓝屏。")
            return
        if pid == self._own_pid:
            notify(self, "warning", "已拒绝操作", "不能结束 Nebula Monitor 自身。")
            return
        box = MessageBox(
            "结束进程",
            f"确定要结束「{name}」（PID {pid}）吗？\n未保存的数据可能会丢失。",
            self.window(),
        )
        box.yesButton.setText("结束进程")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except psutil.TimeoutExpired:
                pass
            notify(self, "success", "已结束进程", f"{name}（PID {pid}）")
        except psutil.NoSuchProcess:
            notify(self, "info", "进程已退出", f"{name} 已不在运行。")
        except psutil.AccessDenied:
            notify(self, "error", "权限不足",
                   f"无法结束「{name}」，请以管理员身份运行 Nebula Monitor 后重试。")
        except Exception as exc:  # noqa: BLE001
            notify(self, "error", "结束进程失败", str(exc))
        self.refresh()
