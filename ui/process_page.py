"""进程管理：概要卡片 + 搜索 / 排序工具栏 + Fluent 表格（图标、内嵌占用条、右键菜单）。

性能要点
--------
- 进程枚举与 exe 路径读取都在后台线程的同一次快照完成。
- 表格直接读取进程快照，只为可见行取图标、绘制占用条。
- 自动刷新（2.5 s）只在页面可见时运行；刷新前后保持选中行与滚动位置。
"""
from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime, timedelta

import psutil
from PySide6.QtCore import (
    Qt, QTimer, QRectF, QSize, QFileInfo, QPoint, QAbstractTableModel, QModelIndex,
)
from PySide6.QtGui import (
    QPainter, QColor, QIcon, QPalette, QFontMetricsF, QKeySequence, QShortcut,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QHeaderView, QAbstractItemView, QFileIconProvider, QApplication,
    QStyleOptionViewItem,
)
from qfluentwidgets import (
    SimpleCardWidget, CaptionLabel, IconWidget, TransparentPushButton, isDarkTheme,
    SearchLineEdit, SegmentedWidget, PushButton, TableView, RoundMenu, Action,
    MessageBox, MessageBoxBase, PlainTextEdit, SubtitleLabel, IndeterminateProgressRing, FluentIcon as FIF,
)
from qfluentwidgets.components.widgets.table_view import TableItemDelegate

from core import processes
from core.process_traffic import Snapshot, Traffic, TrafficSession
from core.sys_stats import fmt_bytes
from ui.common import BasePage, TaskWorker, notify
from ui.widgets import (
    ValueLabel, ElidedBodyLabel, ElidedCaptionLabel, resolve_color, num_font, ui_font,
)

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
# 每帧 Qt 会反复请求同一单元格的多个数据角色，先过滤无关请求。
_DISPLAY, _PATH, _TIP = Qt.DisplayRole, Qt.UserRole, Qt.ToolTipRole
_ALIGN, _FONT = Qt.TextAlignmentRole, Qt.FontRole
_ROLES = frozenset((_DISPLAY, _PATH, _TIP, _ALIGN, _FONT, ROLE_PID, ROLE_VALUE))
_IDLE = Traffic()


# ---------------------------------------------------------------- 后台采集
def _collect(session=None) -> dict:
    rows = processes.list_processes(sort_by="memory", limit=None, include_path=True,
                                    include_start=True)
    try:
        mem_total = psutil.virtual_memory().total
    except Exception:  # noqa: BLE001
        mem_total = 0
    return {"rows": rows, "mem_total": mem_total, "session": session,
            "traffic": session.sample(rows) if session is not None else None}


def _read_details(pid, started=None):
    process = psutil.Process(pid)
    with process.oneshot():
        if started is not None and process.create_time() != started:
            raise RuntimeError("进程已退出，原 PID 已分配给其他程序。")
        fields = [("PID", str(pid))]
        for label, fn in (("名称", process.name), ("路径", process.exe),
                          ("命令行", lambda: subprocess.list2cmdline(process.cmdline())),
                          ("启动时间", lambda: datetime.fromtimestamp(process.create_time()).strftime("%Y-%m-%d %H:%M:%S")),
                          ("运行时长", lambda: str(timedelta(seconds=max(0, int(time.time() - process.create_time()))))),
                          ("线程数", process.num_threads), ("工作集", lambda: fmt_bytes(process.memory_info().rss))):
            try:
                value = str(fn()) or "—"
            except psutil.AccessDenied:
                value = "权限不足"
            fields.append((label, value))
    return "\n\n".join(f"{key}　{value}" for key, value in fields)


def _terminate(pid, name, started):
    try:
        process = psutil.Process(pid)
        if started is None or process.create_time() != started or process.name().casefold() != name.casefold():
            return "warning", "进程已变化", "未结束任何进程，请刷新后重试。"
        process.terminate()
        process.wait(timeout=1.5)
    except psutil.TimeoutExpired:
        return "info", "已发送结束请求", "进程仍在退出，请稍后刷新。"
    except psutil.NoSuchProcess:
        return "info", "进程已退出", f"{name} 已不在运行。"
    except psutil.AccessDenied:
        return "error", "权限不足", f"无法结束「{name}」，请检查权限。"
    return "success", "已结束进程", f"{name}（PID {pid}）"


class _ProcessModel(QAbstractTableModel):
    """每次替换不可变的列表快照，Qt 在绘制时只请求可见单元格。"""

    HEADERS = ("进程", "PID", "CPU", "内存　")
    NETWORK_HEADERS = ("进程", "PID", "下载", "上传", "累计流量　")
    CONNECTION_HEADERS = ("进程", "PID", "已建立的 TCP 连接　")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows: list[processes.ProcessRow] = []
        self.snapshot: Snapshot | None = None
        self.headers = self.HEADERS
        self._mem_total = 0
        self._pid_font = num_font(13)

    def replace(self, rows, mem_total: int, snapshot: Snapshot | None = None) -> bool:
        if self.rows == rows and self._mem_total == mem_total and self.snapshot == snapshot:
            return False
        headers = self.HEADERS
        if snapshot:
            headers = self.NETWORK_HEADERS if snapshot.connections is None else self.CONNECTION_HEADERS
        # 保留同一进程序列的模型和选区，仅通知可见区域重新取数。
        stable = (headers == self.headers and len(self.rows) == len(rows)
                  and all(a.pid == b.pid and a.started == b.started for a, b in zip(self.rows, rows)))
        if not stable:
            self.beginResetModel()
        self.rows = rows
        self._mem_total = mem_total
        self.snapshot = snapshot
        self.headers = headers
        if stable:
            if rows:
                self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, len(headers) - 1))
            return False
        self.endResetModel()
        return True

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and 0 <= section < len(self.headers):
            if role == Qt.DisplayRole:
                return self.headers[section]
            if role == Qt.TextAlignmentRole:
                return (Qt.AlignLeft if section == COL_NAME else Qt.AlignRight) | Qt.AlignVCenter
        return None

    def data(self, index, role=_DISPLAY):
        if role not in _ROLES or not index.isValid() or index.row() >= len(self.rows):
            return None
        row = self.rows[index.row()]
        col = index.column()
        if self.snapshot is not None and col >= 2:
            return self._traffic_data(row.pid, col, role)
        if role == _DISPLAY:
            if col == COL_NAME:
                return row.name
            if col == COL_PID:
                return str(row.pid)
            if col == COL_CPU:
                return f"{row.cpu_percent:.1f}%"
            return row.memory_str or fmt_bytes(row.memory_bytes)
        if role == ROLE_PID:
            return row.pid
        if col == COL_NAME:
            if role == _PATH:
                return row.path
            if role == _TIP:
                return row.path or row.name
        elif col == COL_PID:
            if role == _ALIGN:
                return Qt.AlignRight | Qt.AlignVCenter
            if role == _FONT:
                return self._pid_font
        elif role == ROLE_VALUE:
            if col == COL_CPU:
                return row.cpu_percent
            return row.memory_bytes / self._mem_total * 100 if self._mem_total else 0.0
        return None

    def _traffic_data(self, pid, col, role):
        if role == _ALIGN:
            return Qt.AlignRight | Qt.AlignVCenter
        if role == _FONT:
            return self._pid_font
        snap = self.snapshot
        if not pid or snap.warming or snap.unavailable:
            return "—" if role == _DISPLAY else None
        if snap.connections is not None:
            return str(snap.connections.get(pid, 0)) if role == _DISPLAY else None
        item = snap.rates.get(pid, _IDLE)
        if role == _TIP:
            return f"累计下载 {fmt_bytes(item.received)}，上传 {fmt_bytes(item.sent)}"
        if role == _DISPLAY:
            if col == 4:
                return fmt_bytes(item.total)
            speed = item.download if col == 2 else item.upload
            return f"{fmt_bytes(round(speed))}/s"
        return None


# ---------------------------------------------------------------- 委托
class _ProcDelegate(TableItemDelegate):
    """在 CPU / 内存列绘制「圆角占用条 + 右对齐数值」。"""

    BAR_W = 64

    def __init__(self, parent, icon_for, fallback=None):
        super().__init__(parent)
        self._icon_for = icon_for
        self._fallback = fallback          # 无路径 / 取不到图标时的占位图标（按主题着色）
        self._themed: dict[bool, QIcon] = {}
        self._font = num_font(13)
        self._name_font = ui_font(13)
        self._path_font = ui_font(12)

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        if index.column() == COL_PID or (index.column() != COL_NAME and index.model().snapshot):
            super().initStyleOption(option, index)
            c = resolve_color("TEXT_SUB" if index.column() == COL_PID else "TEXT")
            option.palette.setColor(QPalette.Text, c)
            option.palette.setColor(QPalette.HighlightedText, c)
        else:
            # 名称及占用列由委托自绘；模型仍提供完整文本给无障碍工具。
            option.text = ""
            option.icon = QIcon()
            option.features &= ~QStyleOptionViewItem.HasDecoration

    def _paint_name(self, painter: QPainter, option, index) -> None:
        name = index.data(_DISPLAY) or ""
        path = index.data(_PATH) or ""
        icon = self._icon_for(path)
        r = QRectF(option.rect)
        painter.save()
        x = r.left() + 16
        if self._fallback is not None and icon is self._fallback:
            # 通用程序图标：按主题取弱化色，尺寸略小，与真实程序图标的视觉重量一致
            dark = isDarkTheme()
            themed = self._themed.get(dark)
            if themed is None:
                themed = self._themed[dark] = FIF.APPLICATION.icon(color=resolve_color("TEXT_FAINT"))
            themed.paint(painter, int(x + 2), int(r.center().y() - 8), 16, 16)
        elif isinstance(icon, QIcon) and not icon.isNull():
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
        if col not in (COL_CPU, COL_MEM) or index.model().snapshot is not None:
            return
        value = index.data(ROLE_VALUE)
        text = index.data(_DISPLAY) or ""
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
        idle = value < 0.05 if col == COL_CPU else value < 0.01
        if idle:
            # 几乎为 0：不画空轨道，数值弱化，整列不会被一排空条占满
            painter.setFont(self._font)
            painter.setPen(resolve_color("TEXT_FAINT"))
            painter.drawText(QRectF(bar.right() + 8, option.rect.top(),
                                    r.right() - bar.right() - 8, option.rect.height()),
                             Qt.AlignRight | Qt.AlignVCenter, text)
            painter.restore()
            return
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
        badge = self.badge = _IconBadge(icon)
        lay.addWidget(badge, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(1)
        t = self.title = CaptionLabel(title)
        t.setTextColor(*_SUB)
        col.addWidget(t)
        self.value = ValueLabel("—", unit, size=24)
        col.addWidget(self.value)
        self.sub = ElidedCaptionLabel("")
        self.sub.setTextColor(*_FAINT)
        col.addWidget(self.sub)
        lay.addLayout(col, 1)

    def set_heading(self, title, icon, unit):
        self.title.setText(title)
        self.badge.icon.setIcon(icon)
        self.value.set_value("—", unit)
        self.sub.setText("")


class _IconBadge(QWidget):
    """强调色浅底圆角方块 + 图标。"""

    def __init__(self, icon, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 40)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 11, 11, 11)
        iw = self.icon = IconWidget(icon)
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
        self.ring = IndeterminateProgressRing(start=False)
        self.ring.setFixedSize(36, 36)
        self.ring.setStrokeWidth(3)
        lay.addWidget(self.ring, 0, Qt.AlignHCenter)
        self.icon = IconWidget(FIF.SEARCH)
        self.icon.setFixedSize(32, 32)
        lay.addWidget(self.icon, 0, Qt.AlignHCenter)
        self.title = ElidedBodyLabel("")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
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
        self.title.setText(f"没有找到与「{keyword}」匹配的进程" if len(keyword) <= 30 else "没有找到匹配的进程")
        self.hint.setText("试试其他名称、PID 或程序路径")
        self.show()

    def hide_all(self) -> None:
        self.ring.stop()
        self.hide()


# ---------------------------------------------------------------- 页面
class ProcessPage(BasePage):
    REFRESH_MS = 2500
    TRAFFIC_MS = 2000
    TITLE = "进程管理"
    SUBTITLE = "双击查看详情，Ctrl+C 复制选中行，右键查看更多操作"
    TRAFFIC_TITLE = "进程网速"
    TRAFFIC_SUBTITLE = "按进程统计 TCP / UDP 收发（含本机回环），离开页面即停止统计"

    def __init__(self, parent=None):
        super().__init__("processPage", self.TITLE, self.SUBTITLE, parent)
        self.traffic_btn = PushButton(FIF.WIFI, "进程网速")
        self.traffic_btn.clicked.connect(self._toggle_traffic)
        self.actions.addWidget(self.traffic_btn)
        # 进程网速是进程页的子视图：标题上方放「← 返回进程列表」，与工具详情页头一致
        self.back_btn = TransparentPushButton(FIF.LEFT_ARROW, "返回进程列表")
        self.back_btn.setToolTip("返回进程列表（Esc）")
        self.back_btn.clicked.connect(self._leave_traffic)
        self.back_btn.hide()
        back_row = QHBoxLayout()
        back_row.setContentsMargins(0, 0, 0, 0)
        back_row.addWidget(self.back_btn)
        back_row.addStretch(1)
        self.view.layout().insertLayout(0, back_row)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self._escape,
                  context=Qt.WidgetWithChildrenShortcut)
        self._session: TrafficSession | None = None
        self._traffic: Snapshot | None = None
        self._refresh_pending = False
        self._rows: list[processes.ProcessRow] = []
        self._icon_cache: dict[str, QIcon] = {}
        self._icon_provider = QFileIconProvider()
        self._fallback_icon = FIF.APPLICATION.icon()
        self._mem_total = 0
        self._sys_cpu: float | None = None
        self._sys_mem = None
        self._sort = "memory"
        self._linked_pid = None
        self._worker: TaskWorker | None = None
        self._loaded = False
        self._program_count = 0
        self._top_cpu = None
        self._top_mem = None
        self._own_pid = os.getpid()
        self._details_pending = False

        self._build_summary()
        self._build_toolbar()
        self._build_table()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_filter)
        self.search.textChanged.connect(self._queue_filter)
        self.search.returnPressed.connect(self._apply_filter)
        self.search.searchSignal.connect(self._apply_filter)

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
        self.search.setPlaceholderText("搜索名称、PID 或路径")
        self.search.setAccessibleName("筛选进程")
        self.search.setToolTip("可用空格组合名称和路径，输入 pid:123 精确匹配 PID，Esc 清空")
        self.search.setMinimumWidth(150)
        self.search.setMaximumWidth(280)
        QShortcut(QKeySequence.Find, self, self._focus_search,
                  context=Qt.WidgetWithChildrenShortcut)
        bar.addWidget(self.search, 3)

        sort_lab = self.sort_label = CaptionLabel("排序")
        sort_lab.setTextColor(*_SUB)
        bar.addSpacing(6)
        bar.addWidget(sort_lab)
        self.seg = SegmentedWidget()
        for key, text in (("memory", "内存"), ("cpu", "CPU"), ("name", "名称")):
            self.seg.addItem(key, text)
        self.seg.setCurrentItem(self._sort)
        self.seg.currentItemChanged.connect(self._set_sort)
        self.seg.setFixedWidth(200)
        bar.addWidget(self.seg)

        self.traffic_seg = SegmentedWidget()
        for key, text in (("speed", "网速"), ("download", "下载"),
                          ("upload", "上传"), ("total", "总流量")):
            self.traffic_seg.addItem(key, text)
        self.traffic_seg.setCurrentItem("speed")
        self.traffic_seg.currentItemChanged.connect(self._traffic_sort_changed)
        self.traffic_seg.hide()
        bar.addWidget(self.traffic_seg)

        self.count_label = ElidedCaptionLabel("")
        self.count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.count_label.setTextColor(*_FAINT)
        bar.addWidget(self.count_label, 2)
        self.interval_label = CaptionLabel(f"·　每 {self.REFRESH_MS / 1000:g} 秒刷新")
        self.interval_label.setTextColor(*_FAINT)
        bar.addWidget(self.interval_label)
        bar.addSpacing(4)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        bar.addWidget(self.refresh_btn)
        self.vbox.addLayout(bar)

    def _build_table(self) -> None:
        self.table_box = QWidget()
        grid = QGridLayout(self.table_box)
        grid.setContentsMargins(0, 0, 0, 0)

        t = TableView()
        self.table = t
        self._model = _ProcessModel(t)
        t.setModel(self._model)
        t.setItemDelegate(_ProcDelegate(t, self._icon_for, self._fallback_icon))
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
        self._set_column_widths()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setMinimumHeight(38)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._show_menu)
        t.activated.connect(lambda index: self._details(self._model.rows[index.row()]))
        QShortcut(QKeySequence.Copy, t, self._copy_selected, context=Qt.WidgetWithChildrenShortcut)
        t.setMinimumHeight(360)
        grid.addWidget(t, 0, 0)

        self.overlay = _Overlay()
        grid.addWidget(self.overlay, 0, 0)

        self.vbox.addWidget(self.table_box)

    def _set_column_widths(self):
        widths = {4: (96, 170, 190), 5: (88, 116, 116, 140), 3: (96, 190)}
        for col, width in enumerate(widths[self._model.columnCount()], start=1):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, width)

    # ---------------- 按需进程流量
    def show_traffic(self):
        """从网络页跳转时清除上次 PID 筛选，显示完整排行。"""
        self.search.clear()
        if self._session is None:
            self._toggle_traffic()

    def _toggle_traffic(self):
        if self._session is None:
            self._session = TrafficSession()
            self._set_traffic(Snapshot(warming=True))
        else:
            self._close_traffic()
        self._populate()
        self._update_summary()
        self.table.scrollToTop()
        if self._worker is not None:
            self._refresh_pending = True
        else:
            self.refresh()

    def _escape(self):
        if self.search.text():
            self.search.clear()
        else:
            self._leave_traffic()

    def _leave_traffic(self):
        if self._session is not None:
            self._toggle_traffic()

    def _close_traffic(self):
        if self._session is None:
            return
        # 原生会话可能仍在启动或收尾，关闭工作也交给主窗口能追踪的子线程。
        worker = TaskWorker(self._session.close, parent=self)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        self._session = None
        self._set_traffic(None)

    def _set_traffic(self, snapshot):
        prev = self._traffic
        self._traffic = snapshot
        enabled = snapshot is not None
        fallback = enabled and snapshot.connections is not None
        rates = enabled and not fallback
        if rates != (prev is not None and prev.connections is None):
            if rates:
                self.c_count.set_heading("会话流量", FIF.WIFI, "")
                self.c_cpu.set_heading("下载", FIF.DOWN, "")
                self.c_mem.set_heading("上传", FIF.UP, "")
            else:
                self.c_count.set_heading("进程总数", FIF.APPLICATION, "个")
                self.c_cpu.set_heading("总 CPU 占用", FIF.SPEED_HIGH, "%")
                self.c_mem.set_heading("总内存占用", FIF.TILES, "GB")
                for card in (self.c_count, self.c_cpu, self.c_mem):
                    card.value.set_color("TEXT")
        self.traffic_btn.setVisible(not enabled)
        if self.back_btn.isVisibleTo(self) != enabled:
            self.back_btn.setVisible(enabled)
            QTimer.singleShot(0, self, self._fit_table)   # 返回按钮改变了页头高度，重新让表格贴底
        title = self.TRAFFIC_TITLE if enabled else self.TITLE
        if self.title_label.text() != title:
            self.title_label.setText(title)
        self.seg.setVisible(not enabled)
        self.traffic_seg.setVisible(rates)
        self.sort_label.setVisible(not fallback)
        self.interval_label.setText(f"·　每 {(self.TRAFFIC_MS if rates else self.REFRESH_MS) / 1000:g} 秒刷新")
        subtitle = self.SUBTITLE
        if enabled:
            subtitle = snapshot.note or self.TRAFFIC_SUBTITLE
        self.subtitle_label.setText(subtitle)

    def _traffic_sort_changed(self):
        self._populate()
        self.table.scrollToTop()

    def _traffic_summary(self):
        if self._traffic.warming:
            # 首轮采样前用淡色 0 占位，数值位置与有数据时一致
            for card, unit in ((self.c_count, "B"), (self.c_cpu, "B/s"), (self.c_mem, "B/s")):
                card.value.set_value("0", unit)
                card.value.set_color("TEXT_FAINT")
                card.sub.setText("")
            self.c_count.sub.setText("正在等待首轮网络数据…")
            return
        for card in (self.c_count, self.c_cpu, self.c_mem):
            card.value.set_color("TEXT")
        total = self._traffic.totals
        self.c_count.value.set_value(*fmt_bytes(total.total).split())
        self.c_count.sub.setText(f"{len(self._traffic.rates)} 个进程有流量")
        for card, speed, amount in ((self.c_cpu, total.download, total.received),
                                    (self.c_mem, total.upload, total.sent)):
            card.value.set_value(*(fmt_bytes(round(speed)) + "/s").split())
            card.sub.setText("累计 " + fmt_bytes(amount))

    # ---------------- 可见性 / 尺寸
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._fit_table()
        if self._loaded:
            self._populate()
        else:
            self.overlay.show_loading()
        self.refresh()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.shutdown()

    def shutdown(self):
        self._timer.stop()
        self._filter_timer.stop()
        self.overlay.hide_all()
        self._refresh_pending = False
        self._close_traffic()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit_table()

    def _fit_table(self) -> None:
        """让表格填满页面剩余高度，避免页面与表格双重滚动。"""
        self.interval_label.setVisible(self.viewport().width() >= 880)
        self.search.setPlaceholderText("搜索名称、PID 或路径" if self.viewport().width() >= 800
                                       else "名称/PID/路径")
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
        if self.isVisible() and self._session is None:
            self._update_summary()

    def refresh(self) -> None:
        if not self.isVisible() or self._worker is not None:
            return
        self._timer.stop()
        self.refresh_btn.setEnabled(False)
        w = TaskWorker(_collect, self._session, parent=self)
        w.done.connect(self._on_loaded)
        w.failed.connect(self._on_failed)
        w.finished.connect(self._on_finished)
        self._worker = w
        w.start()

    def _on_finished(self) -> None:
        self._worker.deleteLater()
        self._worker = None
        self.refresh_btn.setEnabled(True)
        if self.isVisible():
            if self._refresh_pending:
                self._refresh_pending = False
                self.refresh()
            else:
                self._timer.start()

    def _on_failed(self, msg: str) -> None:
        self._timer.setInterval(self.REFRESH_MS)
        if self.isVisible() and self._session is not None:
            self._set_traffic(Snapshot(warming=True, note="读取进程流量失败，稍后自动重试"))
            self._populate()
            self._update_summary()
        if self.isVisible() and not self._loaded:
            self.overlay.show_empty("")
            self.overlay.title.setText("读取进程列表失败")
            self.overlay.hint.setText(msg)

    def _on_loaded(self, result: dict) -> None:
        if not self.isVisible() or result.get("session") is not self._session:
            return
        # 首轮建立 CPU 基线。与后续采样共用可取消的定时器，切走时不再唤醒。
        self._timer.setInterval(self.REFRESH_MS if self._loaded else 900)
        self._loaded = True
        self._rows = result["rows"]
        if self._session is not None:
            self._set_traffic(result["traffic"])
            if self._traffic.connections is None:
                self._timer.setInterval(self.TRAFFIC_MS)
        if result.get("mem_total"):
            self._mem_total = self._mem_total or result["mem_total"]
        self._populate()
        self._program_count = len({r.name.casefold() for r in self._rows})
        self._top_cpu = max((r for r in self._rows if r.pid), key=lambda r: r.cpu_percent,
                            default=None)
        self._top_mem = self._rows[0] if self._rows else None
        self._update_summary()

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def show_pid(self, pid: str) -> None:
        """从网络连接定位时仅显示该 PID，用户继续输入后恢复模糊搜索。"""
        self.search.setText(pid)
        self._linked_pid = pid
        self._apply_filter()
        self._focus_search()

    def _queue_filter(self, text: str) -> None:
        self._linked_pid = None
        if not self.isVisible():
            return
        if text:
            self._filter_timer.start()
        else:
            self._apply_filter()

    def _apply_filter(self) -> None:
        self._filter_timer.stop()
        if self.isVisible():
            self._populate()
            self.table.scrollToTop()

    def _set_sort(self, key: str) -> None:
        if key != self._sort:
            self._sort = key
            self._populate()
            self.table.scrollToTop()

    def _sorted_filtered(self) -> list:
        kw = self.search.text().strip().casefold()
        rows = self._rows
        if kw and kw == self._linked_pid:
            rows = [r for r in rows if str(r.pid) == kw]
        elif kw:
            words = kw.split()
            rows = [r for r in rows if all(
                str(r.pid) == word[4:] if word.startswith("pid:") else
                word in r.name.casefold() or word in str(r.pid) or word in r.path.casefold()
                for word in words)]
        if self._traffic is not None:
            if self._traffic.connections is not None:
                return sorted(rows, key=lambda r: -self._traffic.connections.get(r.pid, 0))
            sort = self.traffic_seg.currentRouteKey()
            def score(row):
                data = self._traffic.rates.get(row.pid, _IDLE)
                value = data.download + data.upload if sort == "speed" else getattr(data, sort)
                return -value, -data.total
            return sorted(rows, key=score)
        if self._sort == "cpu":
            # 「System Idle Process」代表空闲时间而非真实负载，放到最后
            return sorted(rows, key=lambda r: (r.pid == 0, -r.cpu_percent, -r.memory_bytes))
        if self._sort == "name":
            return sorted(rows, key=lambda r: (r.name.lower(), r.pid))
        return rows  # 后台按内存降序采集，过滤保持原顺序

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
        selected = next((r for r in self._model.rows if r.pid == sel_pid), None) if sel_pid is not None else None
        scroll = t.verticalScrollBar().value()
        previous_headers = self._model.headers
        if self._model.replace(rows, self._mem_total, self._traffic):
            if self._model.headers != previous_headers:
                self._set_column_widths()
            if selected is not None:
                sel_row = next((i for i, r in enumerate(rows)
                                if r.pid == sel_pid and r.started == selected.started), None)
                if sel_row is None:
                    t.clearSelection()
                else:
                    t.selectRow(sel_row)
            t.verticalScrollBar().setValue(scroll)

        kw = self.search.text().strip()
        if not rows and kw:
            self.overlay.show_empty(kw)
            if kw == self._linked_pid:
                self.overlay.hint.setText("该进程可能已退出，清空搜索可查看其他进程。")
        else:
            self.overlay.hide_all()
        total = len(self._rows)
        txt = (f"显示 {len(rows)} / {total} 个进程" if kw else f"共 {total} 个进程")
        self.count_label.setText(txt)

    def _update_summary(self) -> None:
        if self._traffic is not None and self._traffic.connections is None:
            self._traffic_summary()
            return
        rows = self._rows
        if self._loaded:
            self.c_count.value.set_value(str(len(rows)))
            self.c_count.sub.setText(f"{self._program_count} 个不同程序")
        cpu = self._sys_cpu
        if cpu is None and rows:
            cpu = min(100.0, sum(r.cpu_percent for r in rows if r.pid))
        if cpu is not None:
            self.c_cpu.value.set_value(f"{cpu:.0f}")
        top = self._top_cpu
        if top is not None:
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
        top = self._top_mem
        if top is not None:
            pct = f"已用 {mem.percent:.0f}%　·　" if mem is not None else ""
            self.c_mem.sub.setText(f"{pct}最高：{top.name}　{fmt_bytes(top.memory_bytes)}")

    # ---------------- 右键菜单与操作
    def _selected_pid(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].data(ROLE_PID) if rows else None

    def _copy_selected(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return
        row = selected[0].row()
        values = [self._model.index(row, col).data() for col in range(self._model.columnCount())]
        QApplication.clipboard().setText("\t".join(str(v) for v in values))
        notify(self, "success", "已复制进程信息", duration=1400)

    def _show_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        self.table.selectRow(idx.row())
        row = self._model.rows[idx.row()]
        pid, name, path = row.pid, row.name, row.path

        menu = RoundMenu(parent=self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        a_kill = Action(FIF.CLOSE, "结束进程", triggered=lambda: self._end_process(pid, name, row.started))
        a_open = Action(FIF.FOLDER, "打开文件位置", triggered=lambda: self._open_location(path))
        a_open.setEnabled(bool(path))
        a_kill.setEnabled(row.started is not None and pid not in (0, 4, self._own_pid)
                          and name.casefold() not in _PROTECTED)
        menu.addAction(a_kill)
        menu.addAction(a_open)
        menu.addAction(Action(FIF.INFO, "进程详情", triggered=lambda: self._details(row)))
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

    def _details(self, row):
        if self._details_pending:
            return
        self._details_pending = True
        worker = TaskWorker(_read_details, row.pid, row.started, parent=self)
        worker.done.connect(self._show_details)
        worker.failed.connect(lambda msg: notify(self, "error", "无法读取进程详情", msg) if self.isVisible() else None)
        worker.finished.connect(lambda: setattr(self, "_details_pending", False))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _show_details(self, text):
        if not self.isVisible():
            return
        dialog = MessageBoxBase(self.window())
        dialog.viewLayout.addWidget(SubtitleLabel("进程详情"))
        body = PlainTextEdit()
        body.setReadOnly(True)
        body.setPlainText(text)
        body.setMinimumWidth(max(300, min(600, self.window().width() - 144)))
        body.setMinimumHeight(max(140, min(360, self.window().height() - 244)))
        dialog.viewLayout.addWidget(body)
        dialog.yesButton.setText("复制详情")
        dialog.cancelButton.setText("关闭")
        dialog.cancelButton.setFocus()
        if dialog.exec():
            QApplication.clipboard().setText(text)
            notify(self, "success", "已复制进程详情", duration=1400)
        dialog.deleteLater()

    def _open_location(self, path: str) -> None:
        if not path or not os.path.exists(path):
            notify(self, "warning", "无法打开文件位置", "无法获取该进程的程序路径。")
            return
        try:
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        except OSError as exc:
            notify(self, "error", "打开失败", str(exc))

    def _end_process(self, pid: int, name: str, started: float | None) -> None:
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
        box.cancelButton.setFocus()
        confirmed = box.exec()
        box.deleteLater()
        if not confirmed:
            return
        worker = TaskWorker(_terminate, pid, name, started, parent=self)
        worker.done.connect(lambda result: notify(self, *result))
        worker.failed.connect(lambda msg: notify(self, "error", "结束进程失败", msg))
        worker.finished.connect(self.refresh)
        worker.finished.connect(worker.deleteLater)
        worker.start()
