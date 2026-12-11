"""系统概览：KPI 指标条 + CPU/GPU/内存仪表 + 磁盘与系统信息 + 核心占用。

性能要点：磁盘行控件只创建一次，之后仅更新数值；不可见时不重绘。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QLabel, QHBoxLayout,
    QScrollArea, QFrame,
)

from ui import theme
from ui.widgets import (
    RadialGauge, Sparkline, DonutChart, CoreBars,
    make_card, card_header, info_row, badge, MiniBar, KpiTile,
)
from core import sys_stats
from core.config import get_settings


def _vline() -> QFrame:
    line = QFrame()
    line.setFixedWidth(1)
    line.setStyleSheet(f"background:{theme.BORDER}; border:none;")
    return line


def _short_gpu(name: str) -> str:
    """只去掉厂商前缀，保留 GeForce / Radeon 这类产品线。"""
    text = name.replace("NVIDIA ", "").replace("Intel(R) ", "").replace("AMD ", "")
    return text.strip() or name


class OverviewPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        cfg = get_settings()

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll = scroll
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        inner = QWidget()
        scroll.setWidget(inner)
        root = QVBoxLayout(inner)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(14)

        # ---------- KPI 条 ----------
        kpi_card, kpi_lay = make_card(18, 6)
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(14)
        self.kpi_cpu = KpiTile("CPU 使用率", theme.CHART_CPU)
        self.kpi_mem = KpiTile("内存占用", theme.CHART_MEM)
        self.kpi_disk = KpiTile("系统盘 C:", theme.CHART_DISK)
        self.kpi_gpu = KpiTile("GPU 占用", theme.CHART_GPU)
        tiles = [self.kpi_cpu, self.kpi_mem, self.kpi_disk, self.kpi_gpu]
        for i, tile in enumerate(tiles):
            kpi_row.addWidget(tile, 1)
            if i < len(tiles) - 1:
                kpi_row.addWidget(_vline())
        kpi_lay.addLayout(kpi_row)
        root.addWidget(kpi_card)

        # ---------- 三仪表 ----------
        grid = QGridLayout()
        grid.setSpacing(14)
        grid.setColumnStretch(0, 5)
        grid.setColumnStretch(1, 4)
        grid.setColumnStretch(2, 3)

        # CPU
        self.cpu_card, cpu_lay = make_card()
        self.cpu_badge = badge("—", theme.GREEN, theme.GREEN_SOFT)
        cpu_lay.addWidget(card_header("处理器", "", self.cpu_badge))
        cpu_row = QHBoxLayout()
        cpu_row.setSpacing(12)
        self.cpu_gauge = RadialGauge("CPU", theme.CHART_CPU, 132)
        cpu_row.addWidget(self.cpu_gauge)
        cpu_info_col = QVBoxLayout()
        cpu_info_col.setSpacing(4)
        cpu_info_col.addStretch(1)
        self.cpu_info = info_row("规格", "—")
        self.cpu_freq = info_row("主频", "—")
        self.cpu_temp = info_row("温度", "—")
        self.cpu_percent_text = info_row("负载", "—")
        for w in (self.cpu_info, self.cpu_freq, self.cpu_temp, self.cpu_percent_text):
            cpu_info_col.addWidget(w)
        cpu_info_col.addStretch(1)
        cpu_row.addLayout(cpu_info_col, 1)
        cpu_lay.addLayout(cpu_row)
        self.cpu_spark = Sparkline(theme.CHART_CPU, cfg.history_points)
        self.cpu_spark.setFixedHeight(48)
        cpu_lay.addWidget(self.cpu_spark)
        cpu_lay.addStretch(1)

        # GPU
        self.gpu_card, gpu_lay = make_card()
        self.gpu_badge = badge("—", theme.GREEN, theme.GREEN_SOFT)
        gpu_lay.addWidget(card_header("显卡", "", self.gpu_badge))
        gpu_row = QHBoxLayout()
        gpu_row.setSpacing(12)
        self.gpu_gauge = RadialGauge("GPU", theme.CHART_GPU, 132)
        gpu_row.addWidget(self.gpu_gauge)
        gpu_info_col = QVBoxLayout()
        gpu_info_col.setSpacing(4)
        gpu_info_col.addStretch(1)
        self.gpu_info = info_row("型号", "—")
        self.gpu_mem = info_row("显存", "—")
        self.gpu_temp = info_row("温度", "—")
        for w in (self.gpu_info, self.gpu_mem, self.gpu_temp):
            gpu_info_col.addWidget(w)
        gpu_info_col.addStretch(1)
        gpu_row.addLayout(gpu_info_col, 1)
        gpu_lay.addLayout(gpu_row)
        self.gpu_spark = Sparkline(theme.CHART_GPU, cfg.history_points)
        self.gpu_spark.setFixedHeight(48)
        gpu_lay.addWidget(self.gpu_spark)
        gpu_lay.addStretch(1)

        # 内存
        self.mem_card, mem_lay = make_card()
        self.mem_badge = badge("—", theme.GREEN, theme.GREEN_SOFT)
        mem_lay.addWidget(card_header("内存", "", self.mem_badge))
        mem_row = QHBoxLayout()
        mem_row.setSpacing(10)
        self.mem_donut = DonutChart()
        self.mem_donut.setFixedSize(150, 130)
        mem_row.addWidget(self.mem_donut)
        mem_col = QVBoxLayout()
        mem_col.setSpacing(4)
        mem_col.addStretch(1)
        self.mem_used = info_row("已用", "—")
        self.mem_avail = info_row("可用", "—")
        self.mem_total = info_row("总量", "—")
        for w in (self.mem_used, self.mem_avail, self.mem_total):
            mem_col.addWidget(w)
        mem_col.addStretch(1)
        mem_row.addLayout(mem_col, 1)
        mem_lay.addLayout(mem_row)
        mem_lay.addStretch(1)

        grid.addWidget(self.cpu_card, 0, 0)
        grid.addWidget(self.gpu_card, 0, 1)
        grid.addWidget(self.mem_card, 0, 2)
        root.addLayout(grid)

        # ---------- 磁盘 + 系统信息 ----------
        row2 = QGridLayout()
        row2.setSpacing(14)
        row2.setColumnStretch(0, 7)
        row2.setColumnStretch(1, 5)

        self.disk_card, disk_lay = make_card()
        disk_lay.addWidget(card_header("磁盘分区", "实时占用"))
        self.disk_box = QVBoxLayout()
        self.disk_box.setSpacing(10)
        disk_lay.addLayout(self.disk_box)
        disk_lay.addStretch(1)
        row2.addWidget(self.disk_card, 0, 0)

        self.sys_card, sys_lay = make_card()
        sys_lay.addWidget(card_header("系统信息"))
        self.sys_os = info_row("系统", "—")
        self.sys_cpu = info_row("处理器", "—")
        self.sys_host = info_row("主机名", "—")
        self.sys_uptime = info_row("运行时长", "—")
        for w in (self.sys_os, self.sys_cpu, self.sys_host, self.sys_uptime):
            sys_lay.addWidget(w)
        sys_lay.addStretch(1)
        row2.addWidget(self.sys_card, 0, 1)
        root.addLayout(row2)

        # ---------- 核心占用 ----------
        self.core_card, core_lay = make_card()
        core_lay.addWidget(card_header("CPU 各核心", "悬停查看数值"))
        self.core_bars = CoreBars(theme.CHART_CPU)
        self.core_bars.setMinimumHeight(96)
        core_lay.addWidget(self.core_bars)
        root.addWidget(self.core_card)
        root.addStretch(1)

        self._disk_rows: list[dict] = []
        self._animated = cfg.animations

    # ---------- 数据 ----------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if getattr(self, "_first_show", True):
            self._first_show = False
            self._scroll.verticalScrollBar().setValue(0)

    def set_animated(self, on: bool) -> None:
        self._animated = on
        self.cpu_gauge.set_animated(on)
        self.gpu_gauge.set_animated(on)

    def update_data(self, data: dict) -> None:
        cpu = data["cpu"]
        mem = data["mem"]
        gpu = data["gpu"]
        disks = data["disks"]
        sysinfo = data["sys"]

        # KPI
        self.kpi_cpu.value.setText(f"{cpu.percent:.0f}%")
        self.kpi_cpu.sub.setText(
            f"{cpu.logical} 线程 · {cpu.freq_mhz:.0f} MHz" if cpu.freq_mhz
            else f"{cpu.logical} 线程"
        )
        self.kpi_mem.value.setText(f"{mem.percent:.0f}%")
        self.kpi_mem.sub.setText(
            f"{sys_stats.fmt_bytes(mem.used_bytes)} / {sys_stats.fmt_bytes(mem.total_bytes)}"
        )
        system_disk = self._system_disk(disks)
        if system_disk:
            self.kpi_disk.value.setText(f"{system_disk.percent:.0f}%")
            self.kpi_disk.sub.setText(f"{sys_stats.fmt_bytes(system_disk.free_bytes)} 可用")
        else:
            self.kpi_disk.value.setText("—")
            self.kpi_disk.sub.setText("未检测到")

        # CPU
        c = theme.status_color(cpu.percent)
        self.cpu_gauge.set_color(c)
        self.cpu_gauge.set_value(cpu.percent, f"{cpu.percent:.0f}%", "占用")
        self._set_badge(self.cpu_badge, cpu.percent)
        self.cpu_spark.push(cpu.percent)
        self.cpu_info.value_label.setText(f"{cpu.cores} 核 {cpu.logical} 线程")
        self.cpu_freq.value_label.setText(
            f"{cpu.freq_mhz:.0f} MHz" if cpu.freq_mhz else "—"
        )
        self.cpu_temp.value_label.setText(
            f"{cpu.temp_c:.0f} °C" if cpu.temp_c is not None else "不可用"
        )
        self.cpu_percent_text.value_label.setText(f"{cpu.percent:.0f}%")

        # GPU
        if gpu.available:
            gu = gpu.utilization or 0.0
            self.gpu_gauge.set_color(theme.status_color(gu))
            self.gpu_gauge.set_value(gu, f"{gu:.0f}%", "占用")
            self.gpu_spark.push(gu)
            self._set_badge(self.gpu_badge, gu)
            self.gpu_info.value_label.setText(_short_gpu(gpu.name))
            self.gpu_info.value_label.setToolTip(gpu.name)
            if gpu.mem_total_bytes:
                used_gb = gpu.mem_used_bytes / (1024 ** 3)
                total_gb = gpu.mem_total_bytes / (1024 ** 3)
                self.gpu_mem.value_label.setText(
                    f"{used_gb:.2f} / {total_gb:.1f} GB"
                    if total_gb >= 1 else
                    f"{gpu.mem_used_bytes / 1024 ** 2:.0f} MB"
                )
                self.gpu_mem.value_label.setToolTip(
                    f"{sys_stats.fmt_bytes(gpu.mem_used_bytes)} / "
                    f"{sys_stats.fmt_bytes(gpu.mem_total_bytes)}"
                )
            else:
                self.gpu_mem.value_label.setText("—")
            self.gpu_temp.value_label.setText(
                f"{gpu.temp_c:.0f} °C" if gpu.temp_c is not None else "—"
            )
            self.kpi_gpu.value.setText(f"{gu:.0f}%")
            self.kpi_gpu.sub.setText(
                f"显存 {gpu.mem_percent:.0f}%" if gpu.mem_percent is not None else gpu.name
            )
        else:
            self.gpu_gauge.set_value(0, "--", "不可用")
            self.gpu_info.value_label.setText("未检测到独立显卡")
            self.gpu_mem.value_label.setText("—")
            self.gpu_temp.value_label.setText("—")
            self.gpu_badge.setText("不可用")
            self.kpi_gpu.value.setText("—")
            self.kpi_gpu.sub.setText("NVML 不可用")

        # 内存
        self.mem_donut.set_data(
            [("已用", mem.used_bytes, theme.CHART_MEM),
             ("可用", mem.available_bytes, theme.TRACK)],
            center_top=f"{mem.percent:.0f}%",
            center_bottom="占用",
        )
        self._set_badge(self.mem_badge, mem.percent)
        self.mem_used.value_label.setText(sys_stats.fmt_bytes(mem.used_bytes))
        self.mem_avail.value_label.setText(sys_stats.fmt_bytes(mem.available_bytes))
        self.mem_total.value_label.setText(sys_stats.fmt_bytes(mem.total_bytes))

        if cpu.per_core:
            self.core_bars.set_values(cpu.per_core)

        self._sync_disks(disks)

        self.sys_os.value_label.setText(sysinfo.os_name)
        self.sys_cpu.value_label.setText(sysinfo.cpu_model)
        self.sys_host.value_label.setText(sysinfo.hostname)
        self.sys_uptime.value_label.setText(sys_stats.fmt_uptime(sysinfo.uptime_seconds))

    @staticmethod
    def _set_badge(label: QLabel, percent: float) -> None:
        color = theme.status_color(percent)
        soft = (theme.GREEN_SOFT if color == theme.GREEN
                else theme.AMBER_SOFT if color == theme.AMBER else theme.RED_SOFT)
        label.setText("正常" if color == theme.GREEN
                      else "偏高" if color == theme.AMBER else "过高")
        label.setStyleSheet(
            f"background:{soft}; color:{color}; border-radius:9px; "
            f"padding:3px 9px; font-weight:700; font-size:11px;"
        )

    @staticmethod
    def _system_disk(disks):
        for d in disks:
            if d.mount.rstrip("\\").upper() == "C:":
                return d
        return disks[0] if disks else None

    def _sync_disks(self, disks) -> None:
        """仅在磁盘数量变化时创建控件，否则只更新数值。"""
        if len(disks) != len(self._disk_rows):
            for row in self._disk_rows:
                row["widget"].deleteLater()
            self._disk_rows.clear()
            for _ in disks:
                self._disk_rows.append(self._make_disk_row())

        for row, d in zip(self._disk_rows, disks):
            row["name"].setText(d.mount)
            pct = d.percent
            row["bar"].set_value(pct, theme.status_color(pct))
            row["info"].setText(
                f"{sys_stats.fmt_bytes(d.used_bytes)} / {sys_stats.fmt_bytes(d.total_bytes)}"
            )
            row["free"].setText(f"{sys_stats.fmt_bytes(d.free_bytes)} 可用")
            row["widget"].setToolTip(
                f"{d.mount}  {pct:.0f}% 已用\n"
                f"总容量 {sys_stats.fmt_bytes(d.total_bytes)}"
            )

    def _make_disk_row(self) -> dict:
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        name = QLabel("—")
        name.setStyleSheet("font-weight:700; font-size:12.5px; background:transparent;")
        name.setFixedWidth(48)
        bar = MiniBar(theme.CHART_DISK, show_text=True, height=7)
        top.addWidget(name)
        top.addWidget(bar, 1)
        v.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(48, 0, 0, 0)
        info = QLabel("—")
        info.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:11px; background:transparent;"
        )
        free = QLabel("—")
        free.setStyleSheet(
            f"color:{theme.TEXT_FAINT}; font-size:11px; background:transparent;"
        )
        bottom.addWidget(info)
        bottom.addStretch(1)
        bottom.addWidget(free)
        v.addLayout(bottom)

        self.disk_box.addWidget(wrap)
        return {"widget": wrap, "name": name, "bar": bar, "info": info, "free": free}
