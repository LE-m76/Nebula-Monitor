"""Windows 优化页：一键优化流水线（内存/临时文件/DNS/电源计划）+ 实时日志。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
    QPlainTextEdit, QMessageBox, QScrollArea, QFrame,
)

from ui import theme
from ui.widgets import make_card, card_header, MiniBar, badge, ToggleSwitch, info_row
from core import optimizer
from core.config import get_settings


class _OptWorker(QThread):
    log = Signal(str)
    done = Signal(dict)

    def __init__(self, tasks: dict, cfg, parent=None):
        super().__init__(parent)
        self._tasks = tasks
        self._cfg = cfg

    def run(self) -> None:
        try:
            result = optimizer.run_optimization(
                self._tasks, self._cfg, log=lambda s: self.log.emit(s)
            )
        except Exception as exc:  # noqa: BLE001
            self.log.emit(f"优化失败：{exc.__class__.__name__}")
            result = {"freed_bytes": 0, "steps": [], "ok": 0}
        self.done.emit(result)


class OptimizePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = get_settings()
        self._worker = None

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

        cols = QHBoxLayout()
        cols.setSpacing(14)

        # ---------- 一键优化 ----------
        left, left_lay = make_card()
        left.setMaximumWidth(430)
        left_lay.addWidget(card_header("一键优化", "全部为本机安全操作"))

        tip = QLabel("勾选需要的项目，一次执行并输出结果。所有操作可逆、不改系统策略。")
        tip.setWordWrap(True)
        tip.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:12px; background:transparent;"
        )
        left_lay.addWidget(tip)

        self.c_memory = ToggleSwitch()
        self.c_temp = ToggleSwitch()
        self.c_dns = ToggleSwitch()
        self.c_power = ToggleSwitch()
        for label, sw, hint in (
            ("释放内存", self.c_memory, "工作集 + 待机列表"),
            ("清理临时文件", self.c_temp, "用户 / 系统 / 缩略图"),
            ("刷新 DNS 缓存", self.c_dns, "修复域名解析异常"),
            ("切换高性能电源", self.c_power, "笔记本会增加耗电"),
        ):
            row = QWidget()
            row.setStyleSheet("background: transparent;")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 3, 0, 3)
            text = QVBoxLayout()
            text.setSpacing(0)
            t = QLabel(label)
            t.setStyleSheet("background: transparent; font-size: 12.5px;")
            h = QLabel(hint)
            h.setStyleSheet(
                f"background: transparent; color:{theme.TEXT_FAINT}; font-size: 11px;"
            )
            text.addWidget(t)
            text.addWidget(h)
            rl.addLayout(text, 1)
            rl.addWidget(sw)
            left_lay.addWidget(row)
            sw.setChecked(True)
        self.c_power.setChecked(False)

        self.progress = MiniBar(theme.PRIMARY, show_text=False, height=4)
        self.progress.hide()
        left_lay.addWidget(self.progress)

        self.status = QLabel("就绪")
        self.status.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:12px; background:transparent;"
        )
        left_lay.addWidget(self.status)

        self.run_btn = QPushButton("立即优化")
        self.run_btn.setObjectName("Primary")
        self.run_btn.setMinimumHeight(38)
        self.run_btn.clicked.connect(self._run)
        left_lay.addWidget(self.run_btn)

        note = QLabel(
            "· 只清理临时目录与缓存，不触碰个人文件\n"
            "· 电源计划可在上方随时切换回来\n"
            "· 全部操作即时生效，无需重启"
        )
        note.setWordWrap(True)
        note.setStyleSheet(
            f"color:{theme.TEXT_FAINT}; font-size:11px; background:transparent;"
            f" padding-top:6px;"
        )
        left_lay.addWidget(note)
        left_lay.addStretch(1)
        cols.addWidget(left, 0, Qt.AlignTop)

        # ---------- 电源计划 + 当前状态 ----------
        mid_col = QVBoxLayout()
        mid_col.setSpacing(14)
        mid, mid_lay = make_card()
        mid.setMaximumWidth(320)
        mid_lay.addWidget(card_header("电源计划"))
        self.plan_badge = badge("—", theme.GREEN, theme.GREEN_SOFT)
        mid_lay.addWidget(self.plan_badge)
        self.plan_hint = QLabel("高性能可提升响应速度，笔记本会增加耗电。")
        self.plan_hint.setWordWrap(True)
        self.plan_hint.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:11.5px; background:transparent;"
        )
        mid_lay.addWidget(self.plan_hint)
        for key, label in (("balanced", "平衡"), ("high", "高性能"), ("saver", "节能")):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, k=key: self._set_plan(k))
            mid_lay.addWidget(btn)
        self.plan_note = QLabel("")
        self.plan_note.setWordWrap(True)
        self.plan_note.setStyleSheet(
            f"color:{theme.TEXT_FAINT}; font-size:11px; background:transparent;"
        )
        mid_lay.addWidget(self.plan_note)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{theme.BORDER}; border:none;")
        mid_lay.addSpacing(6)
        mid_lay.addWidget(line)
        mid_lay.addSpacing(6)

        cap = QLabel("当前状态")
        cap.setStyleSheet(
            f"background:transparent; color:{theme.TEXT}; font-weight:700;"
            f" font-size:12.5px;"
        )
        mid_lay.addWidget(cap)
        self.st_mem = info_row("内存占用", "—")
        self.st_disk = info_row("系统盘可用", "—")
        self.st_boot = info_row("开机自启", "—")
        self.st_os = info_row("系统版本", "—")
        for w in (self.st_mem, self.st_disk, self.st_boot, self.st_os):
            mid_lay.addWidget(w)
        mid_col.addWidget(mid, 0, Qt.AlignTop)
        mid_col.addStretch(1)
        cols.addLayout(mid_col, 0)

        # ---------- 建议 ----------
        tips, tips_lay = make_card()
        tips_lay.addWidget(card_header("使用建议"))
        for title, body in (
            ("内存吃紧时", "先执行「释放内存」，工作集与待机列表会立即归还。"),
            ("C 盘见红时", "清理临时文件与 Windows 更新缓存，通常能腾出 1–3 GB。"),
            ("游戏或剪辑前", "把电源计划切到高性能，减少降频与卡顿。"),
            ("网页打不开时", "刷新 DNS 缓存，绕过运营商或本地缓存异常。"),
        ):
            t = QLabel(f"· {title}")
            t.setStyleSheet(
                f"background:transparent; color:{theme.TEXT}; font-weight:600;"
                f" font-size:12px; padding-top:6px;"
            )
            b = QLabel(body)
            b.setWordWrap(True)
            b.setStyleSheet(
                f"background:transparent; color:{theme.TEXT_SUB}; font-size:11.5px;"
                f" padding-left:10px;"
            )
            tips_lay.addWidget(t)
            tips_lay.addWidget(b)
        tips_lay.addStretch(1)
        cols.addWidget(tips, 1)

        # ---------- 日志 ----------
        right, right_lay = make_card()
        right_lay.addWidget(card_header("执行日志"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(200)
        self.log.setPlaceholderText("执行优化后，这里会显示每一步的结果…")
        right_lay.addWidget(self.log, 1)
        clear_btn = QPushButton("清空日志")
        clear_btn.setObjectName("Ghost")
        clear_btn.clicked.connect(self.log.clear)
        right_lay.addWidget(clear_btn, 0, Qt.AlignRight)

        root.addLayout(cols, 0)
        root.addWidget(right, 1)

    # ---------- 状态 ----------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_plan()
        self._refresh_state()

    def _refresh_state(self) -> None:
        from core import sys_stats

        try:
            import psutil
            mem = psutil.virtual_memory()
            self.st_mem.value_label.setText(
                f"{mem.percent:.0f}%  ({sys_stats.fmt_bytes(mem.used)} / "
                f"{sys_stats.fmt_bytes(mem.total)})"
            )
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            self.st_disk.value_label.setText(f"{sys_stats.fmt_bytes(disk.free)} 可用")
        except Exception:  # noqa: BLE001
            self.st_mem.value_label.setText("—")

        self.st_boot.value_label.setText("已开启" if self.cfg.autostart else "未开启")
        try:
            import platform
            build = int(platform.version().split(".")[-1])
            self.st_os.value_label.setText(
                "Windows 11" if build >= 22000 else "Windows 10"
            )
        except Exception:  # noqa: BLE001
            self.st_os.value_label.setText("Windows")

    # ---------- 电源 ----------
    def _refresh_plan(self) -> None:
        key, label = optimizer.active_power_plan()
        self.plan_badge.setText(f"当前：{label}")
        color = theme.GREEN if key == "balanced" else theme.AMBER
        soft = theme.GREEN_SOFT if key == "balanced" else theme.AMBER_SOFT
        self.plan_badge.setStyleSheet(
            f"background:{soft}; color:{color}; border-radius:9px; "
            f"padding:4px 10px; font-weight:700; font-size:11.5px;"
        )

    def _set_plan(self, key: str) -> None:
        ok, msg = optimizer.set_power_plan(key)
        self.plan_note.setText(msg)
        if ok:
            self._refresh_plan()
            self.log.appendPlainText(f"[电源] {msg}")
        else:
            QMessageBox.warning(self, "切换失败", msg)

    # ---------- 优化 ----------
    def _run(self) -> None:
        tasks = {
            "memory": self.c_memory.isChecked(),
            "temp": self.c_temp.isChecked(),
            "dns": self.c_dns.isChecked(),
            "power": self.c_power.isChecked(),
        }
        if not any(tasks.values()):
            QMessageBox.information(self, "提示", "请至少勾选一项。")
            return

        self.run_btn.setEnabled(False)
        self.run_btn.setText("优化中…")
        self.progress.show()
        self.progress.set_value(12)
        self.status.setText("执行中…")
        self.log.appendPlainText("— 开始优化 —")

        self._worker = _OptWorker(tasks, self.cfg, self)
        self._worker.log.connect(self._append_log)
        self._worker.done.connect(self._finish)
        self._worker.start()

    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _finish(self, result: dict) -> None:
        from core.sys_stats import fmt_bytes

        self.progress.set_value(100)
        self.progress.hide()
        self.run_btn.setEnabled(True)
        self.run_btn.setText("立即优化")
        self.status.setText(
            f"完成：{result.get('ok', 0)} 项成功，释放 {fmt_bytes(result.get('freed_bytes', 0))}"
        )
        self.log.appendPlainText("— 优化结束 —\n")
        self._refresh_plan()
        if self._worker is not None:
            self._worker.wait(500)
            self._worker = None
