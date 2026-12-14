"""系统概览：KPI 指标行 + CPU / GPU / 内存详情 + 各核心网格 + 磁盘分区 + I/O + 系统信息。

性能要点
--------
- 所有控件只在构造时创建一次，刷新时仅更新数值（相同文本不重复 setText）。
- 曲线、仪表、核心网格均为自绘控件，颜色在 paintEvent 里按主题解析；
  页面不可见时 update() 不会触发绘制，后台持续喂数据保证曲线连续。
- 磁盘分区行仅在分区列表变化时重建。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QSizePolicy,
)
from qfluentwidgets import (
    SimpleCardWidget, CaptionLabel, StrongBodyLabel, BodyLabel,
    FluentIcon as FIF, IconWidget,
)

from core import sys_stats
from core.config import get_settings
from ui.common import BasePage, Card, StatusPill
from ui.widgets import (
    RadialGauge, HistoryChart, CoreGrid, MiniBar, ValueLabel, Dot,
    ElidedBodyLabel, ElidedCaptionLabel, num_font, status_spec,
)

_SUB = (QColor("#5B6779"), QColor("#AAB4C3"))
_FAINT = (QColor("#8F9BAD"), QColor("#7D8797"))


# ---------------------------------------------------------------- 格式化
def _split(text: str) -> tuple[str, str]:
    """「1.2 MB」→ ("1.2", "MB")。"""
    parts = text.split(" ", 1)
    return (parts[0], parts[1]) if len(parts) == 2 else (text, "")


def _rate_parts(bps: float) -> tuple[str, str]:
    v, u = _split(sys_stats.fmt_bytes(int(max(0.0, bps))))
    return v, f"{u}/s"


def _rate_short(bps: float) -> str:
    v, u = _split(sys_stats.fmt_bytes(int(max(0.0, bps))))
    if v.endswith(".0"):
        v = v[:-2]
    return f"{v} {u}/s"


def _gb(n: int | None) -> str:
    if not n:
        return "—"
    return f"{n / 1024 ** 3:.1f}"


def _short_gpu(name: str) -> str:
    text = name.replace("NVIDIA ", "").replace("Intel(R) ", "").replace("AMD ", "")
    return text.strip() or name


def _caption(text: str, faint: bool = False) -> CaptionLabel:
    lab = CaptionLabel(text)
    lab.setTextColor(*(_FAINT if faint else _SUB))
    return lab


def _num_body(text: str = "—") -> ElidedBodyLabel:
    """数值型正文：等宽数字、右对齐、过长省略。"""
    lab = ElidedBodyLabel(text)
    f = num_font(13, QFont.Weight.DemiBold)
    lab.setFont(f)
    lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return lab


# ---------------------------------------------------------------- 小部件
class _InfoGrid(QWidget):
    """左标签 / 右数值的两列信息表。"""

    def __init__(self, keys: list[str], parent=None):
        super().__init__(parent)
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self._vals: dict[str, ElidedBodyLabel] = {}
        for row, key in enumerate(keys):
            k = _caption(key)
            k.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            v = _num_body()
            g.addWidget(k, row, 0, Qt.AlignLeft | Qt.AlignVCenter)
            g.addWidget(v, row, 1)
            self._vals[key] = v
        g.setColumnStretch(1, 1)
        g.setRowStretch(len(keys), 1)

    def set(self, key: str, value: str) -> None:
        self._vals[key].setText(value)


class _Legend(QWidget):
    """图例：彩色圆点 + 名称。"""

    def __init__(self, items: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        for i, (text, color) in enumerate(items):
            if i:
                lay.addSpacing(8)
            lay.addWidget(Dot(color, 7), 0, Qt.AlignVCenter)
            lay.addWidget(_caption(text))


class _KpiCard(SimpleCardWidget):
    """顶部指标卡：标题 + 大数值 + 说明 + 迷你曲线。"""

    def __init__(self, title: str, color: str, icon, unit: str = "%",
                 series: list[tuple[str, str]] | None = None,
                 y_max: float | None = 100.0, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(150)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 10)
        lay.setSpacing(2)

        head = QHBoxLayout()
        head.setSpacing(7)
        iw = IconWidget(icon)
        iw.setFixedSize(14, 14)
        head.addWidget(iw, 0, Qt.AlignVCenter)
        head.addWidget(_caption(title))
        head.addStretch(1)
        self.pill = StatusPill("—", "gray")
        head.addWidget(self.pill, 0, Qt.AlignVCenter)
        lay.addLayout(head)
        lay.addSpacing(6)

        self.value = ValueLabel("—", unit, size=26)
        lay.addWidget(self.value)
        self.sub = ElidedCaptionLabel("")
        self.sub.setTextColor(*_FAINT)
        lay.addWidget(self.sub)
        lay.addSpacing(4)

        fmt = (lambda v: f"{v:.0f}%") if y_max is not None else _rate_short
        self.spark = HistoryChart(capacity=40, y_max=y_max, grid=False,
                                  formatter=fmt, min_auto=1024.0)
        self.spark.set_line_width(1.6)
        self.spark.set_fill_alpha(56)
        for label, c in (series or [("", color)]):
            self.spark.add_series(label, c)
        self.spark.setFixedHeight(38)
        lay.addWidget(self.spark)


class _MetricCard(Card):
    """CPU / GPU / 内存详情卡：仪表 + 信息表 + 历史曲线。"""

    def __init__(self, title: str, icon, color: str, keys: list[str],
                 series: list[tuple[str, str]], gauge_title: str, parent=None):
        super().__init__(title, icon=icon, padding=18, spacing=12, parent=parent)
        self.pill = StatusPill("—", "gray")
        self.head_right.addWidget(self.pill)

        self.model = ElidedCaptionLabel("")
        self.model.setTextColor(*_SUB)
        self.body.addWidget(self.model)

        top = QHBoxLayout()
        top.setSpacing(16)
        self.gauge = RadialGauge(gauge_title, color, 112)
        top.addWidget(self.gauge, 0, Qt.AlignVCenter)
        self.info = _InfoGrid(keys)
        self.info.setMaximumWidth(300)
        top.addWidget(self.info, 1, Qt.AlignVCenter)
        top.addStretch(0)
        self.body.addLayout(top)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.chart_caption = _caption("使用率历史", faint=True)
        row.addWidget(self.chart_caption)
        row.addStretch(1)
        if len(series) > 1:
            row.addWidget(_Legend(series))
        self.body.addLayout(row)

        self.chart = HistoryChart(capacity=60, y_max=100.0, grid=True, axis_labels=True)
        for label, c in series:
            self.chart.add_series(label, c)
        self.chart.setMinimumHeight(118)
        self.chart.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.body.addWidget(self.chart, 1)


class _DiskRow(QWidget):
    def __init__(self, mount: str, is_system: bool, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        iw = IconWidget(FIF.FOLDER)
        iw.setFixedSize(16, 16)
        head.addWidget(iw, 0, Qt.AlignVCenter)
        name = StrongBodyLabel(mount.rstrip("\\"))
        head.addWidget(name)
        if is_system:
            head.addWidget(StatusPill("系统盘", "blue"), 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.pct = ValueLabel("—", "%", size=16, align=Qt.AlignRight)
        self.pct.setFixedWidth(70)
        head.addWidget(self.pct)
        lay.addLayout(head)
        self.bar = MiniBar("CHART_DISK", height=6)
        lay.addWidget(self.bar)
        self.detail = _caption("", faint=True)
        f = self.detail.font()
        self.detail.setFont(f)
        lay.addWidget(self.detail)

    def update_disk(self, d) -> None:
        self.pct.set_value(f"{d.percent:.0f}")
        lvl = status_spec(d.percent)
        self.pct.set_color("TEXT" if lvl == "GREEN" else lvl)
        self.bar.set_value(d.percent, "CHART_DISK" if lvl == "GREEN" else lvl)
        text = (f"已用 {sys_stats.fmt_bytes(d.used_bytes)}  /  共 "
                f"{sys_stats.fmt_bytes(d.total_bytes)}　·　可用 {sys_stats.fmt_bytes(d.free_bytes)}")
        if self.detail.text() != text:
            self.detail.setText(text)


class _RateStat(QWidget):
    """I/O 速率数值：圆点 + 名称，下方大号数值。"""

    def __init__(self, label: str, color: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(Dot(color, 7), 0, Qt.AlignVCenter)
        head.addWidget(_caption(label))
        head.addStretch(1)
        lay.addLayout(head)
        self.value = ValueLabel("0", "B/s", size=19)
        self.value.setMinimumWidth(120)
        lay.addWidget(self.value)

    def set_rate(self, bps: float) -> None:
        self.value.set_value(*_rate_parts(bps))


class _Field(QWidget):
    """系统信息字段：上标签、下数值（过长省略 + 悬停提示）。"""

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        lay.addWidget(_caption(key))
        self.value = ElidedBodyLabel("—")
        f = self.value.font()
        f.setWeight(QFont.Weight.DemiBold)
        self.value.setFont(f)
        lay.addWidget(self.value)

    def set(self, text: str) -> None:
        self.value.setText(text)


# ---------------------------------------------------------------- 页面
class OverviewPage(BasePage):
    def __init__(self, parent=None):
        super().__init__("overviewPage", "系统概览",
                         "实时查看 CPU、显卡、内存、磁盘与网络状态", parent)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._history = 60
        self._sys_drive = os.environ.get("SYSTEMDRIVE", "C:").upper()
        self._cpu_peak = 0.0
        self.latest_sample = None
        self._pending_render = False
        self._disk_rows: dict[str, _DiskRow] = {}
        self._disk_keys: tuple = ()
        self._static_done = False

        self._build_kpis()
        self._build_metrics()
        self._build_cores()
        self._build_bottom()

        from ui.navigation import RouteLink
        from qfluentwidgets import PushButton
        self._routes = [RouteLink(w,target,label) for w,target,label in (
            (self.k_net,'network','网络详情'),(self.net_chart,'network','网络详情'),
            (self.k_cpu,'process','进程管理'),(self.m_cpu,'process','进程管理'),
            (self.k_mem,'clean','内存清理'),(self.m_mem,'clean','内存清理'),
            (self.k_disk,'storage','空间分析'),(self.d_card,'storage','空间分析'),
            (self.disk_chart,'storage','空间分析'),(self.k_gpu,'history','性能历史'),
            (self.m_gpu,'history','性能历史'),(self.sys_card,'hardware','硬件信息'))]
        for text,target in (('网络详情','network'),('蓝牙设备','devices'),('电池管理','battery'),('历史记录','history')):
            button = PushButton(text)
            button.clicked.connect(lambda checked=False,t=target:self.window().goto(t))
            self.actions.addWidget(button)

        cfg = get_settings()
        self.set_history(cfg.history_points)
        self.set_animated(cfg.animations)

    # ---------------- 构建
    def _build_kpis(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        self.k_cpu = _KpiCard("CPU", "CHART_CPU", FIF.SPEED_HIGH)
        self.k_mem = _KpiCard("内存", "CHART_MEM", FIF.TILES)
        self.k_disk = _KpiCard("系统盘", "CHART_DISK", FIF.FOLDER)
        self.k_gpu = _KpiCard("GPU", "CHART_GPU", FIF.GAME)
        self.k_net = _KpiCard("网络下载", "CHART_NET_DOWN", FIF.WIFI, unit="B/s",
                              series=[("下载", "CHART_NET_DOWN"), ("上传", "CHART_NET_UP")],
                              y_max=None)
        self.k_disk.spark.set_series_color(0, "CHART_DISK")
        for c in (self.k_cpu, self.k_mem, self.k_disk, self.k_gpu, self.k_net):
            row.addWidget(c, 1)
        self.vbox.addLayout(row)

    def _build_metrics(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        self.m_cpu = _MetricCard(
            "处理器", FIF.SPEED_HIGH, "CHART_CPU",
            ["频率", "核心", "温度", "平均", "峰值"],
            [("使用率", "CHART_CPU")], "CPU")
        self.m_gpu = _MetricCard(
            "显卡", FIF.GAME, "CHART_GPU",
            ["显存", "显存占用", "温度", "驱动"],
            [("核心", "CHART_GPU"), ("显存", "CHART_MEM")], "GPU")
        self.m_mem = _MetricCard(
            "内存", FIF.TILES, "CHART_MEM",
            ["已用", "可用", "总量", "已提交"],
            [("使用率", "CHART_MEM")], "内存")
        for c in (self.m_cpu, self.m_gpu, self.m_mem):
            row.addWidget(c, 1)
        self.vbox.addLayout(row)

    def _build_cores(self) -> None:
        self.c_card = Card("CPU 各核心", "悬停查看平均与峰值", icon=FIF.IOT)
        self.core_count = _caption("", faint=True)
        self.c_card.head_right.addWidget(self.core_count)
        self.cores = CoreGrid("CHART_CPU", capacity=40)
        self.c_card.body.addWidget(self.cores)
        self.vbox.addWidget(self.c_card)

    def _build_bottom(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)

        self.d_card = Card("磁盘分区", icon=FIF.FOLDER)
        self.d_summary = _caption("", faint=True)
        self.d_card.head_right.addWidget(self.d_summary)
        self.d_list = QVBoxLayout()
        self.d_list.setSpacing(16)
        self.d_card.body.addLayout(self.d_list)
        left = QVBoxLayout()
        left.setSpacing(12)
        left.addWidget(self.d_card)
        self.sys_card = self._build_sysinfo()
        self.sys_card.set_hint("点击查看硬件信息")
        left.addWidget(self.sys_card, 1)
        row.addLayout(left, 1)

        self.io_card = Card("网络与磁盘 I/O", icon=FIF.SYNC)
        net_head = QHBoxLayout()
        net_head.setSpacing(24)
        self.s_down = _RateStat("网络下载", "CHART_NET_DOWN")
        self.s_up = _RateStat("网络上传", "CHART_NET_UP")
        net_head.addWidget(self.s_down)
        net_head.addWidget(self.s_up)
        net_head.addStretch(1)
        self.io_card.body.addLayout(net_head)
        self.net_chart = HistoryChart(60, y_max=None, axis_labels=True,
                                      formatter=_rate_short, min_auto=10 * 1024)
        self.net_chart.add_series("下载", "CHART_NET_DOWN")
        self.net_chart.add_series("上传", "CHART_NET_UP")
        self.net_chart.setMinimumHeight(92)
        self.io_card.body.addWidget(self.net_chart, 1)

        disk_head = QHBoxLayout()
        disk_head.setSpacing(24)
        self.s_read = _RateStat("磁盘读取", "CHART_DISK")
        self.s_write = _RateStat("磁盘写入", "CHART_GPU")
        disk_head.addWidget(self.s_read)
        disk_head.addWidget(self.s_write)
        disk_head.addStretch(1)
        self.io_card.body.addSpacing(4)
        self.io_card.body.addLayout(disk_head)
        self.disk_chart = HistoryChart(60, y_max=None, axis_labels=True,
                                       formatter=_rate_short, min_auto=100 * 1024)
        self.disk_chart.add_series("读取", "CHART_DISK")
        self.disk_chart.add_series("写入", "CHART_GPU")
        self.disk_chart.setMinimumHeight(92)
        self.io_card.body.addWidget(self.disk_chart, 1)
        row.addWidget(self.io_card, 1)

        self.vbox.addLayout(row)

    def _build_sysinfo(self) -> Card:
        card = Card("系统信息", icon=FIF.INFO)
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(14)
        keys = ["操作系统", "系统版本", "计算机名", "已运行",
                "处理器", "核心 / 线程", "显卡", "内存总量"]
        self.f: dict[str, _Field] = {}
        cols = 2
        for i, k in enumerate(keys):
            fld = _Field(k)
            self.f[k] = fld
            grid.addWidget(fld, i // cols, i % cols)
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        card.body.addLayout(grid)
        card.body.addStretch(1)
        return card

    # ---------------- 主窗口接口
    def set_animated(self, on: bool) -> None:
        for m in (self.m_cpu, self.m_gpu, self.m_mem):
            m.gauge.set_animated(on)

    def set_history(self, points: int) -> None:
        self._history = int(points)
        for m in (self.m_cpu, self.m_gpu, self.m_mem):
            m.chart.set_capacity(points)
        self.net_chart.set_capacity(points)
        self.disk_chart.set_capacity(points)
        for k in (self.k_cpu, self.k_mem, self.k_disk, self.k_gpu, self.k_net):
            k.spark.set_capacity(min(points, 40))
        self.cores.set_capacity(min(points, 40))
        try:
            secs = round(points * get_settings().refresh_ms / 1000)
            cap = f"使用率历史 · 最近 {secs} 秒"
        except Exception:  # noqa: BLE001
            cap = "使用率历史"
        for m in (self.m_cpu, self.m_gpu, self.m_mem):
            m.chart_caption.setText(cap)

    def update_data(self, data: dict) -> None:
        """曲线保持连续，隐藏时只记采样，回到本页再绘制最新一帧。"""
        self.latest_sample = data
        cpu, mem, gpu, io = (data.get(k) for k in ("cpu", "mem", "gpu", "io"))
        if cpu is not None:
            self._cpu_peak = max(self._cpu_peak, float(cpu.percent))
            self.k_cpu.spark.push_values(cpu.percent)
            self.m_cpu.chart.push_values(cpu.percent)
            if cpu.per_core:
                self.cores.set_values(cpu.per_core)
        if mem is not None:
            self.k_mem.spark.push_values(mem.percent)
            self.m_mem.chart.push_values(mem.percent)
        if gpu is not None and gpu.available and gpu.utilization is not None:
            self.k_gpu.spark.push_values(gpu.utilization)
            self.m_gpu.chart.push_values(gpu.utilization, gpu.mem_percent)
        if io is not None:
            self.net_chart.push_values(io.net_down_bps, io.net_up_bps)
            self.k_net.spark.push_values(io.net_down_bps, io.net_up_bps)
            self.disk_chart.push_values(io.disk_read_bps, io.disk_write_bps)
            # 磁盘迷你图以 100 MB/s 为满量程
            self.k_disk.spark.push_values(min(100.0, (io.disk_read_bps + io.disk_write_bps) / 1024**2))
        self._pending_render = not self.isVisible()
        if not self._pending_render:
            self._render(data)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._pending_render:
            self._pending_render = False
            self._render(self.latest_sample)

    def _render(self, data: dict) -> None:
        cpu = data.get("cpu")
        mem = data.get("mem")
        gpu = data.get("gpu")
        io = data.get("io")
        disks = data.get("disks") or []
        sysinfo = data.get("sys")

        if cpu is not None:
            self._update_cpu(cpu)
        if mem is not None:
            self._update_mem(mem)
        self._update_gpu(gpu)
        self._update_disks(disks)
        if io is not None:
            self._update_io(io)
        self._update_sys(sysinfo, cpu, gpu, mem)

    # ---------------- 分项
    def _update_cpu(self, cpu) -> None:
        pct = float(cpu.percent)
        lvl = status_spec(pct)
        color = "CHART_CPU" if lvl == "GREEN" else lvl

        k = self.k_cpu
        k.value.set_value(f"{pct:.0f}")
        k.pill.set_percent(pct)
        freq = f"{cpu.freq_mhz / 1000:.2f} GHz" if cpu.freq_mhz else ""
        k.sub.setText("　·　".join(x for x in (f"{cpu.logical} 线程", freq) if x))

        m = self.m_cpu
        m.pill.set_percent(pct)
        m.model.setText(cpu.model or "未知处理器")
        m.gauge.set_color(color)
        m.gauge.set_value(pct, f"{pct:.0f}%")
        m.info.set("频率", freq or "—")
        m.info.set("核心", f"{cpu.cores} 核 {cpu.logical} 线程")
        m.info.set("温度", f"{cpu.temp_c:.0f} °C" if cpu.temp_c else "—")
        hist = m.chart._series[0].data  # noqa: SLF001
        avg = sum(hist) / len(hist) if hist else pct
        m.info.set("平均", f"{avg:.0f}%")
        m.info.set("峰值", f"{self._cpu_peak:.0f}%")

        if cpu.per_core:
            n = len(cpu.per_core)
            txt = f"{n} 个逻辑处理器"
            if self.core_count.text() != txt:
                self.core_count.setText(txt)

    def _update_mem(self, mem) -> None:
        pct = float(mem.percent)
        lvl = status_spec(pct)
        k = self.k_mem
        k.value.set_value(f"{pct:.0f}")
        k.pill.set_percent(pct)
        k.sub.setText(f"{_gb(mem.used_bytes)} / {_gb(mem.total_bytes)} GB")

        m = self.m_mem
        m.pill.set_percent(pct)
        m.model.setText(f"物理内存 {_gb(mem.total_bytes)} GB")
        m.gauge.set_color("CHART_MEM" if lvl == "GREEN" else lvl)
        m.gauge.set_value(pct, f"{pct:.0f}%")
        m.info.set("已用", sys_stats.fmt_bytes(mem.used_bytes))
        m.info.set("可用", sys_stats.fmt_bytes(mem.available_bytes))
        m.info.set("总量", sys_stats.fmt_bytes(mem.total_bytes))
        if getattr(mem, "commit_total_bytes", 0):
            m.info.set("已提交", f"{_gb(mem.commit_used_bytes)}/{_gb(mem.commit_total_bytes)} GB")

    def _update_gpu(self, gpu) -> None:
        k, m = self.k_gpu, self.m_gpu
        if gpu is None or not gpu.available or gpu.utilization is None:
            name = gpu.name if gpu is not None else "未检测到独立显卡"
            note = gpu.note if gpu is not None else ""
            k.value.set_value("—", "")
            k.pill.set_state("不可用", "gray")
            k.sub.setText(_short_gpu(name))
            m.pill.set_state("不可用", "gray")
            m.model.setText(name)
            m.gauge.set_dim(True)
            m.gauge.set_value(0, "—", "")
            m.info.set("显存", "—")
            m.info.set("显存占用", "—")
            m.info.set("温度", "—")
            m.info.set("驱动", "—")
            m.chart.set_placeholder(note or "未检测到可读取的显卡数据")
            k.spark.set_placeholder("")
            return

        util = float(gpu.utilization)
        lvl = status_spec(util)
        k.value.set_value(f"{util:.0f}", "%")
        k.pill.set_percent(util)
        if gpu.mem_total_bytes:
            k.sub.setText(f"显存 {_gb(gpu.mem_used_bytes)} / {_gb(gpu.mem_total_bytes)} GB")
        else:
            k.sub.setText(_short_gpu(gpu.name))

        m.pill.set_percent(util)
        m.model.setText(gpu.name)
        m.gauge.set_dim(False)
        m.gauge.set_color("CHART_GPU" if lvl == "GREEN" else lvl)
        m.gauge.set_value(util, f"{util:.0f}%")
        if gpu.mem_total_bytes:
            m.info.set("显存", f"{_gb(gpu.mem_used_bytes)}/{_gb(gpu.mem_total_bytes)} GB")
        m.info.set("显存占用", f"{gpu.mem_percent:.0f}%" if gpu.mem_percent is not None else "—")
        m.info.set("温度", f"{gpu.temp_c:.0f} °C" if gpu.temp_c is not None else "—")
        m.info.set("驱动", gpu.driver_version or "—")

    def _update_disks(self, disks) -> None:
        keys = tuple(d.mount for d in disks)
        if keys != self._disk_keys:
            self._disk_keys = keys
            while self.d_list.count():
                item = self.d_list.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            self._disk_rows.clear()
            for d in disks:
                row = _DiskRow(d.mount, d.mount.upper().startswith(self._sys_drive))
                self._disk_rows[d.mount] = row
                self.d_list.addWidget(row)
        total = used = 0
        for d in disks:
            self._disk_rows[d.mount].update_disk(d)
            total += d.total_bytes
            used += d.used_bytes
        if disks:
            txt = f"{len(disks)} 个分区　·　共 {sys_stats.fmt_bytes(total)}"
            if self.d_summary.text() != txt:
                self.d_summary.setText(txt)

        sysd = next((d for d in disks if d.mount.upper().startswith(self._sys_drive)),
                    disks[0] if disks else None)
        k = self.k_disk
        if sysd is not None:
            k.value.set_value(f"{sysd.percent:.0f}")
            k.pill.set_percent(sysd.percent)
            k.sub.setText(f"可用 {sys_stats.fmt_bytes(sysd.free_bytes)}")

    def _update_io(self, io) -> None:
        self.s_down.set_rate(io.net_down_bps)
        self.s_up.set_rate(io.net_up_bps)
        self.s_read.set_rate(io.disk_read_bps)
        self.s_write.set_rate(io.disk_write_bps)

        k = self.k_net
        k.value.set_value(*_rate_parts(io.net_down_bps))
        k.sub.setText(f"上传 {_rate_short(io.net_up_bps)}")
        busy = io.net_down_bps + io.net_up_bps > 1024 * 1024
        k.pill.set_state("活跃" if busy else "空闲", "blue" if busy else "gray")

    def _update_sys(self, info, cpu, gpu, mem) -> None:
        if info is not None:
            self.f["已运行"].set(sys_stats.fmt_uptime(info.uptime_seconds))
        if self._static_done:
            return
        if info is None:
            return
        self.f["操作系统"].set(info.os_name)
        self.f["系统版本"].set(info.os_version)
        self.f["计算机名"].set(info.hostname)
        self.f["处理器"].set(info.cpu_model or (cpu.model if cpu else "—"))
        if cpu is not None:
            self.f["核心 / 线程"].set(f"{cpu.cores} 核 {cpu.logical} 线程")
        self.f["显卡"].set(gpu.name if gpu is not None else "—")
        if mem is not None:
            self.f["内存总量"].set(sys_stats.fmt_bytes(mem.total_bytes))
        self._static_done = True
