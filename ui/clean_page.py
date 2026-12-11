"""清理页：内存释放（工作集 + 原生内存列表）与磁盘白名单清理。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QThread, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QCheckBox, QMessageBox, QScrollArea, QFrame,
)

from ui import theme
from ui.widgets import (
    make_card, card_header, badge, MiniBar, RadialGauge, CheckMark,
)
from core import sys_stats, disk_cleaner, memory_cleaner
from core.config import get_settings


class _ScanWorker(QThread):
    """磁盘扫描放到后台线程，避免首次进入清理页时界面卡住。"""

    done = Signal(list)

    def run(self) -> None:
        try:
            self.done.emit(disk_cleaner.scan())
        except Exception:  # noqa: BLE001
            self.done.emit([])


class CleanPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = get_settings()
        self._targets: list[disk_cleaner.CleanTarget] = []
        self._checks: list = []
        self._holders: list[QWidget] = []

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        inner = QWidget()
        scroll.setWidget(inner)

        root = QVBoxLayout(inner)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(14)

        # ---------- 内存 ----------
        mem_card, mem_lay = make_card()
        self.mem_badge = badge("—", theme.GREEN, theme.GREEN_SOFT)
        mem_lay.addWidget(card_header("内存释放", "不结束任何进程", self.mem_badge))

        body = QHBoxLayout()
        body.setSpacing(18)

        self.gauge = RadialGauge("当前占用", theme.CHART_MEM, 132)
        body.addWidget(self.gauge)

        info = QVBoxLayout()
        info.setSpacing(6)
        self.mem_title = QLabel("—")
        self.mem_title.setStyleSheet(
            "font-size:15px; font-weight:700; background:transparent;"
        )
        info.addWidget(self.mem_title)
        self.mem_detail = QLabel("")
        self.mem_detail.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:12px; background:transparent;"
        )
        info.addWidget(self.mem_detail)

        self.area_label = QLabel("")
        self.area_label.setWordWrap(True)
        self.area_label.setStyleSheet(
            f"color:{theme.TEXT_FAINT}; font-size:11.5px; background:transparent;"
        )
        info.addWidget(self.area_label)

        self.mem_status = QLabel("")
        self.mem_status.setWordWrap(True)
        self.mem_status.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:12px; background:transparent;"
        )
        info.addWidget(self.mem_status)
        info.addStretch(1)

        self.admin_hint = QLabel("")
        self.admin_hint.setWordWrap(True)
        self.admin_hint.setStyleSheet(
            f"color:{theme.AMBER}; font-size:11.5px; background:transparent;"
        )
        info.addWidget(self.admin_hint)

        body.addLayout(info, 1)

        side = QVBoxLayout()
        side.setSpacing(8)
        self.mem_btn = QPushButton("一键释放内存")
        self.mem_btn.setObjectName("Primary")
        self.mem_btn.setMinimumWidth(150)
        self.mem_btn.clicked.connect(self._clean_memory)
        side.addWidget(self.mem_btn)
        self.mem_hint = QLabel("参考 Mem Reduct 清理机制")
        self.mem_hint.setAlignment(Qt.AlignCenter)
        self.mem_hint.setStyleSheet(
            f"color:{theme.TEXT_FAINT}; font-size:11px; background:transparent;"
        )
        side.addWidget(self.mem_hint)
        side.addStretch(1)
        body.addLayout(side)
        mem_lay.addLayout(body)
        root.addWidget(mem_card)

        # ---------- 磁盘 ----------
        disk_card, disk_lay = make_card()
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(card_header("磁盘清理", "仅临时/缓存，不碰个人文件"))
        head.addStretch(1)
        self.scan_btn = QPushButton("重新扫描")
        self.scan_btn.clicked.connect(self.scan)
        head.addWidget(self.scan_btn)
        self.clean_btn = QPushButton("清理所选")
        self.clean_btn.setObjectName("Primary")
        self.clean_btn.clicked.connect(self._clean_disk)
        head.addWidget(self.clean_btn)
        disk_lay.addLayout(head)

        self.targets_box = QVBoxLayout()
        self.targets_box.setSpacing(2)
        disk_lay.addLayout(self.targets_box)

        self.progress = MiniBar(theme.PRIMARY, show_text=False, height=4)
        self.progress.hide()
        disk_lay.addWidget(self.progress)

        self.disk_status = QLabel("正在扫描…")
        self.disk_status.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:12px; background:transparent;"
        )
        disk_lay.addWidget(self.disk_status)

        # ---------- 磁盘空间 ----------
        space_card, space_lay = make_card()
        space_card.setFixedWidth(340)
        space_lay.addWidget(card_header("磁盘空间", "实时占用"))
        self.disk_rows_box = QVBoxLayout()
        self.disk_rows_box.setSpacing(10)
        space_lay.addLayout(self.disk_rows_box)
        space_lay.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(disk_card, 1)
        row.addWidget(space_card, 0)
        root.addLayout(row, 0)
        root.addStretch(1)

        self._disk_widgets: list = []
        self._scanned = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_disks()
        if not self._scanned:
            self._scanned = True
            # 首次进入清理页才扫描，避免拖慢程序启动
            QTimer.singleShot(50, self.scan)

    def _refresh_disks(self) -> None:
        """磁盘容量行：数量不变时只更新数值，避免反复重建控件。"""
        try:
            disks = sys_stats.collect_disks()
        except Exception:  # noqa: BLE001
            return

        if len(disks) != len(self._disk_widgets):
            for w in self._disk_widgets:
                w["holder"].setParent(None)
                w["holder"].deleteLater()
            self._disk_widgets.clear()
            for _d in disks:
                holder = QWidget()
                holder.setStyleSheet("background: transparent;")
                v = QVBoxLayout(holder)
                v.setContentsMargins(0, 0, 0, 0)
                v.setSpacing(5)
                top = QHBoxLayout()
                name = QLabel("")
                name.setStyleSheet(
                    "background:transparent; font-weight:700; font-size:12.5px;"
                )
                pct = QLabel("")
                pct.setStyleSheet(
                    f"background:transparent; color:{theme.TEXT_SUB}; font-size:11.5px;"
                )
                top.addWidget(name)
                top.addStretch(1)
                top.addWidget(pct)
                v.addLayout(top)
                bar = MiniBar(theme.PRIMARY, show_text=False, height=6)
                v.addWidget(bar)
                sub = QLabel("")
                sub.setStyleSheet(
                    f"background:transparent; color:{theme.TEXT_FAINT}; font-size:11px;"
                )
                v.addWidget(sub)
                self.disk_rows_box.addWidget(holder)
                self._disk_widgets.append(
                    {"holder": holder, "name": name, "pct": pct, "bar": bar, "sub": sub}
                )

        for d, w in zip(disks, self._disk_widgets):
            w["name"].setText(d.device.rstrip("\\\\"))
            w["pct"].setText(f"{d.percent:.0f}%")
            w["bar"].set_value(d.percent)
            w["sub"].setText(
                f"{sys_stats.fmt_bytes(d.used_bytes)} / {sys_stats.fmt_bytes(d.total_bytes)}"
                f"  ·  可用 {sys_stats.fmt_bytes(d.free_bytes)}"
            )

    # ---------- 内存 ----------
    def refresh_memory(self, percent: float, used: int, total: int) -> None:
        color = theme.status_color(percent)
        self.gauge.set_color(color)
        self.gauge.set_value(percent, f"{percent:.0f}%", "占用")
        soft = (theme.GREEN_SOFT if color == theme.GREEN
                else theme.AMBER_SOFT if color == theme.AMBER else theme.RED_SOFT)
        self.mem_badge.setText("健康" if color == theme.GREEN
                               else "偏高" if color == theme.AMBER else "过高")
        self.mem_badge.setStyleSheet(
            f"background:{soft}; color:{color}; border-radius:9px; "
            f"padding:3px 9px; font-weight:700; font-size:11px;"
        )
        self.mem_title.setText(f"{sys_stats.fmt_bytes(used)} 已用 / {sys_stats.fmt_bytes(total)}")
        self.mem_detail.setText(f"可用 {sys_stats.fmt_bytes(total - used)}")

        areas = []
        if self.cfg.clean_working_set:
            areas.append("工作集")
        if self.cfg.clean_standby_list:
            areas.append("待机列表")
        if self.cfg.clean_modified_page:
            areas.append("修改页")
        if self.cfg.clean_combined_list:
            areas.append("合并列表")
        if self.cfg.clean_system_cache:
            areas.append("系统缓存")
        self.area_label.setText("清理范围：" + "、".join(areas or ["工作集"]))

    def _clean_memory(self) -> None:
        self.mem_btn.setEnabled(False)
        self.mem_btn.setText("清理中…")
        try:
            result = memory_cleaner.clean_memory(self.cfg)
            ok_areas = [k for k, v in result["areas"].items() if v]
            area_text = "、".join(ok_areas) if ok_areas else "工作集"
            freed = sys_stats.fmt_bytes(result["freed_bytes"])
            self.mem_status.setText(
                f"已释放 {freed}（处理 {result['processed']} 个进程；区域：{area_text}）"
            )
            if not result["is_admin"]:
                self.admin_hint.setText(
                    "非管理员运行：部分待机/修改列表清理可能受限，"
                    "右键「以管理员身份运行」可完整清理。"
                )
        except Exception as exc:  # noqa: BLE001
            self.mem_status.setText(f"内存清理失败：{exc.__class__.__name__}")
        finally:
            self.mem_btn.setEnabled(True)
            self.mem_btn.setText("一键释放内存")

    # ---------- 磁盘 ----------
    def scan(self) -> None:
        if getattr(self, "_scanning", False):
            return
        self._scanning = True
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("扫描中…")
        self.disk_status.setText("正在扫描临时文件与缓存，请稍候…")
        self._scan_worker = _ScanWorker(self)
        self._scan_worker.done.connect(self._apply_scan)
        self._scan_worker.start()

    def _apply_scan(self, targets) -> None:
        self._scanning = False
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("重新扫描")
        for w in self._holders:
            self.targets_box.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._holders.clear()
        self._checks.clear()
        self._targets = targets

        total = 0
        max_size = max((t.size_bytes for t in self._targets), default=0) or 1
        for t in self._targets:
            total += t.size_bytes
            default_on = bool(getattr(self.cfg, f"disk_{t.key}", t.size_bytes > 0))
            label = (f"{t.label}   {sys_stats.fmt_bytes(t.size_bytes)}"
                     f"  ·  {t.file_count} 项")
            check = CheckMark(label)
            check.setToolTip(t.description)
            check.setChecked(default_on)
            check.setEnabled(t.size_bytes > 0 or t.key == "recycle_bin")
            if t.irreversible:
                check.set_danger(True)

            holder = QWidget()
            holder.setStyleSheet("background: transparent;")
            h = QHBoxLayout(holder)
            h.setContentsMargins(2, 0, 2, 0)
            h.setSpacing(10)
            h.addWidget(check, 1)
            bar = MiniBar(theme.PRIMARY, show_text=False, height=5)
            bar.setFixedWidth(110)
            bar.set_value(t.size_bytes / max_size * 100 if max_size else 0)
            h.addWidget(bar)
            self.targets_box.addWidget(holder)
            self._holders.append(holder)
            self._checks.append(check)

        self.disk_status.setText(
            f"可释放约 {sys_stats.fmt_bytes(total)}；被占用或无权限的文件会自动跳过"
        )

    def _clean_disk(self) -> None:
        selected = [t for t, c in zip(self._targets, self._checks) if c.isChecked()]
        if not selected:
            QMessageBox.information(self, "提示", "请先勾选要清理的项目。")
            return
        total_size = sum(t.size_bytes for t in selected)
        msg = (f"将清理 {len(selected)} 项，约 {sys_stats.fmt_bytes(total_size)}。\n"
               "被占用或无权限的文件会自动跳过。是否继续？")
        if any(t.irreversible for t in selected):
            msg += "\n\n注意：包含回收站等不可逆项目，删除后无法恢复。"
        confirm = QMessageBox.question(
            self, "确认清理", msg,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return

        self.progress.show()
        self.progress.set_value(0)
        freed = removed = skipped = 0
        for i, t in enumerate(selected):
            result = disk_cleaner.clean_target(t)
            freed += result["freed_bytes"]
            removed += result["removed_files"]
            skipped += result["skipped_files"]
            self.progress.set_value((i + 1) / len(selected) * 100)
        self.disk_status.setText(
            f"已清理 {sys_stats.fmt_bytes(freed)}，删除 {removed} 项"
            + (f"，跳过 {skipped} 项" if skipped else "")
        )
        self.progress.hide()
        self.scan()
