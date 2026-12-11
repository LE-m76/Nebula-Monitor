"""系统优化页：一键优化流水线（内存 / 临时文件 / DNS / 电源计划）+ 步骤状态与日志。

右列为电源计划切换、系统状态（含开机自启开关）与 Windows 设置快捷入口。
所有可能阻塞的调用（powercfg、ipconfig、文件清理）都放在 ``TaskWorker`` 后台线程。
"""
from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QSizePolicy,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CheckBox, PrimaryPushButton, PushButton,
    TransparentPushButton, TransparentToolButton, SegmentedWidget, SwitchButton,
    PlainTextEdit, IndicatorPosition, FluentIcon as FIF, qconfig,
)

from core import optimizer, sys_stats
from core.config import get_settings
from ui import theme
from ui.common import BasePage, Card, StatusPill, KeyValueGrid, TaskWorker, notify, hline
from ui.clean_page import ElidedCaption, muted, icon_box

_STEP = "\x00step\t"

_TASKS = (
    ("memory", "释放内存", "裁剪进程工作集并清理待机列表，不结束任何进程", True),
    ("temp", "清理临时文件", "用户临时文件、系统临时文件与缩略图缓存", True),
    ("dns", "刷新 DNS 缓存", "解决网页打不开、域名解析异常等问题", True),
    ("power", "切换高性能电源", "减少降频与卡顿；笔记本会增加耗电", False),
)

_PLANS = (
    ("balanced", "平衡", "按需提升性能，兼顾能耗与发热，适合日常使用。"),
    ("high", "高性能", "保持较高频率，减少降频与卡顿；笔记本耗电更快。"),
    ("saver", "节能", "降低性能以延长续航，适合外出使用电池时。"),
)


def _run_pipeline(tasks: dict, cfg, progress) -> dict:
    """后台线程中执行：日志与步骤状态都通过 progress(str) 送回界面线程。"""
    return optimizer.run_optimization(
        tasks, cfg, log=progress,
        step=lambda key, state, detail="": progress(f"{_STEP}{key}\t{state}\t{detail}"),
    )


def _fmt_uptime(seconds: int) -> str:
    days, rem = divmod(max(int(seconds), 0), 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days} 天")
    if hours or days:
        parts.append(f"{hours} 小时")
    parts.append(f"{minutes} 分钟")
    return " ".join(parts)


def _os_text(info) -> str:
    try:
        build = int(str(info.os_version).split(".")[-1])
    except (ValueError, AttributeError):
        return getattr(info, "os_name", "Windows") or "Windows"
    name = "Windows 11" if build >= 22000 else "Windows 10"
    return f"{name}（{build}）"


# ================================================================ 步骤图标
class StepIcon(QWidget):
    """自绘步骤状态：idle / pending / running / done / failed / skipped。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self._state = "idle"
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._spin)
        qconfig.themeChanged.connect(self.update)

    def set_state(self, state: str) -> None:
        self._state = state
        if state == "running":
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _spin(self) -> None:
        self._angle = (self._angle + 24) % 360
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 2, 14, 14)
        st = self._state
        if st in ("idle", "pending"):
            pen = QPen(QColor(theme.TEXT_FAINT if st == "pending" else theme.BORDER_STRONG))
            pen.setWidthF(1.6)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r)
        elif st == "skipped":
            pen = QPen(QColor(theme.TEXT_FAINT))
            pen.setWidthF(1.6)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(6, 9, 12, 9)
        elif st == "running":
            pen = QPen(QColor(theme.TRACK))
            pen.setWidthF(2.0)
            p.setPen(pen)
            p.drawEllipse(r)
            pen.setColor(QColor(theme.accent()))
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(r, int(-self._angle * 16), 100 * 16)
        else:
            ok = st == "done"
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.GREEN if ok else theme.RED))
            p.drawEllipse(QRectF(1, 1, 16, 16))
            pen = QPen(QColor("#FFFFFF"))
            pen.setWidthF(1.8)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            if ok:
                p.drawPolyline([QPointF(5, 9), QPointF(8, 12), QPointF(13, 6.5)])
            else:
                p.drawLine(6, 6, 12, 12)
                p.drawLine(12, 6, 6, 12)
        p.end()


class _TaskRow(QWidget):
    """一键优化中的一项：勾选 · 名称/说明 · 结果 · 状态图标。"""

    def __init__(self, key: str, title: str, desc: str, checked: bool, parent=None):
        super().__init__(parent)
        self.key = key
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 9, 4, 9)
        lay.setSpacing(12)

        self.check = CheckBox()
        self.check.setFixedWidth(22)
        self.check.setChecked(checked)
        lay.addWidget(self.check, 0, Qt.AlignVCenter)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(BodyLabel(title))
        self.desc = muted(ElidedCaption(desc))
        texts.addWidget(self.desc)
        lay.addLayout(texts, 1)

        self.result = muted(CaptionLabel(""))
        self.result.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.result.setMinimumWidth(self.result.fontMetrics().horizontalAdvance("释放 1023.9 MB") + 4)
        lay.addWidget(self.result)

        self.icon = StepIcon()
        lay.addWidget(self.icon, 0, Qt.AlignVCenter)

    def set_state(self, state: str, detail: str = "") -> None:
        self.icon.set_state(state)
        text = {
            "pending": "等待中",
            "running": "执行中…",
            "skipped": "未勾选",
            "idle": "",
        }.get(state, detail or ("完成" if state == "done" else "失败"))
        self.result.setText(text)
        if state == "failed":
            self.result.setTextColor(QColor(theme._LIGHT["RED"]), QColor(theme._DARK["RED"]))
        elif state == "done":
            self.result.setTextColor(QColor(theme._LIGHT["GREEN"]), QColor(theme._DARK["GREEN"]))
        else:
            muted(self.result)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.check.isEnabled():
            self.check.setChecked(not self.check.isChecked())
        super().mouseReleaseEvent(e)


# ================================================================ 页面
class OptimizePage(BasePage):
    def __init__(self, parent=None):
        super().__init__("optimizePage", "系统优化",
                         "一键执行常用的安全优化，并管理电源计划与开机自启", parent)
        self.cfg = get_settings()
        self._workers: list[TaskWorker] = []
        self._rows: dict[str, _TaskRow] = {}
        self._running = False
        self._plan_loaded = False
        self._plan_guard = False
        self._log_lines = 0

        cols = QHBoxLayout()
        cols.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(16)
        left.addWidget(self._build_run_card())
        left.addWidget(self._build_tips_card())
        left.addStretch(1)
        cols.addLayout(left, 3)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(16)
        right.addWidget(self._build_power_card())
        right.addWidget(self._build_status_card())
        right.addWidget(self._build_links_card())
        right.addStretch(1)
        right_w = QWidget()
        right_w.setLayout(right)
        right_w.setMinimumWidth(300)
        right_w.setMaximumWidth(380)
        cols.addWidget(right_w, 0)
        self.vbox.addLayout(cols)

    # ------------------------------------------------------------ 构建
    def _build_run_card(self) -> Card:
        card = Card("一键优化", "全部为可逆的安全操作", icon=FIF.SPEED_HIGH)
        self.state_pill = StatusPill("就绪", "gray")
        card.head_right.addWidget(self.state_pill)

        intro = muted(CaptionLabel("勾选需要的项目后点击「立即优化」，每一步的结果会实时显示在右侧。"))
        intro.setWordWrap(True)
        card.body.addWidget(intro)

        box = QVBoxLayout()
        box.setSpacing(0)
        for i, (key, title, desc, on) in enumerate(_TASKS):
            if i:
                box.addWidget(hline())
            row = _TaskRow(key, title, desc, on)
            row.check.stateChanged.connect(lambda *_: self._update_run_btn())
            self._rows[key] = row
            box.addWidget(row)
        card.body.addLayout(box)

        card.body.addWidget(hline())
        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.summary = muted(ElidedCaption("尚未执行优化"))
        foot.addWidget(self.summary, 1)
        self.run_btn = PrimaryPushButton(FIF.SPEED_HIGH, "立即优化")
        self.run_btn.setMinimumSize(160, 40)
        self.run_btn.clicked.connect(self._run)
        foot.addWidget(self.run_btn)
        card.body.addLayout(foot)

        # 可折叠日志
        log_head = QHBoxLayout()
        log_head.setSpacing(6)
        self.log_toggle = TransparentPushButton(FIF.CHEVRON_RIGHT, "执行日志")
        self.log_toggle.clicked.connect(self._toggle_log)
        log_head.addWidget(self.log_toggle)
        self.log_count = muted(CaptionLabel(""))
        log_head.addWidget(self.log_count)
        log_head.addStretch(1)
        self.log_clear = TransparentToolButton(FIF.DELETE)
        self.log_clear.setToolTip("清空日志")
        self.log_clear.clicked.connect(self._clear_log)
        log_head.addWidget(self.log_clear)
        card.body.addWidget(hline())
        card.body.addLayout(log_head)

        self.log = PlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(180)
        self.log.setPlaceholderText("执行优化后，这里会逐行显示每一步的结果…")
        self.log.hide()
        card.body.addWidget(self.log)
        self._update_log_head()
        self._update_run_btn()
        return card

    def _build_tips_card(self) -> Card:
        card = Card("使用建议", icon=FIF.DICTIONARY)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(14)
        for i, (title, body) in enumerate((
            ("内存吃紧时", "先执行「释放内存」，工作集与待机列表会立即归还给系统。"),
            ("C 盘空间不足时", "清理临时文件；更多缓存可到「清理」页按需勾选。"),
            ("游戏或剪辑前", "把电源计划切到高性能，减少降频与卡顿。"),
            ("网页打不开时", "刷新 DNS 缓存，绕过本地或运营商的解析缓存异常。"),
        )):
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(BodyLabel(title))
            lab = muted(CaptionLabel(body))
            lab.setWordWrap(True)
            cell.addWidget(lab)
            cell.addStretch(1)
            grid.addLayout(cell, i // 2, i % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        return card

    def _build_power_card(self) -> Card:
        card = Card("电源计划", icon=FIF.POWER_BUTTON)
        self.plan_seg = SegmentedWidget()
        for key, label, _desc in _PLANS:
            self.plan_seg.addItem(key, label)
        self.plan_seg.currentItemChanged.connect(self._on_plan_clicked)
        card.body.addWidget(self.plan_seg)
        self.plan_desc = muted(CaptionLabel("正在读取当前电源计划…"))
        self.plan_desc.setWordWrap(True)
        card.body.addWidget(self.plan_desc)
        return card

    def _build_status_card(self) -> Card:
        card = Card("系统状态", icon=FIF.INFO)
        self.grid = KeyValueGrid(["内存占用", "系统盘可用", "系统版本", "运行时长"])
        card.body.addWidget(self.grid)
        card.body.addWidget(hline())

        row = QHBoxLayout()
        row.setSpacing(8)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(BodyLabel("开机自启"))
        texts.addWidget(muted(CaptionLabel("登录 Windows 后自动在托盘运行")))
        row.addLayout(texts, 1)
        self.auto_switch = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
        self.auto_switch.setOnText("已开启")
        self.auto_switch.setOffText("已关闭")
        self.auto_switch.setChecked(optimizer.autostart_enabled())
        self.auto_switch.checkedChanged.connect(self._on_autostart)
        row.addWidget(self.auto_switch, 0, Qt.AlignVCenter)
        card.body.addLayout(row)
        return card

    def _build_links_card(self) -> Card:
        card = Card("Windows 设置", icon=FIF.SETTING)
        tip = muted(CaptionLabel("在系统设置中管理存储感知与开机启动项。"))
        tip.setWordWrap(True)
        card.body.addWidget(tip)
        row = QHBoxLayout()
        row.setSpacing(8)
        for icon, text, uri in (
            (FIF.FOLDER, "存储设置", "ms-settings:storagesense"),
            (FIF.APPLICATION, "启动应用", "ms-settings:startupapps"),
        ):
            btn = PushButton(icon, text)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.clicked.connect(lambda _=False, u=uri: self._open_settings(u))
            row.addWidget(btn)
        card.body.addLayout(row)
        links = QHBoxLayout()
        for text,target in (("管理启动项","startup"),("分析磁盘空间","storage"),("查看清理记录","history")):
            button = PushButton(text)
            button.clicked.connect(lambda checked=False,t=target:self.window().goto(t))
            links.addWidget(button)
        card.body.addLayout(links)
        return card

    # ------------------------------------------------------------ 页面契约
    def update_data(self, data: dict) -> None:
        mem = data.get("mem")
        if mem is not None:
            self.grid.set("内存占用", f"{mem.percent:.0f}%  ·  "
                          f"{sys_stats.fmt_bytes(mem.used_bytes)} / "
                          f"{sys_stats.fmt_bytes(mem.total_bytes)}")
        disks = data.get("disks") or []
        sysdrive = os.environ.get("SystemDrive", "C:").upper()
        d = next((x for x in disks if x.mount.upper().startswith(sysdrive)),
                 disks[0] if disks else None)
        if d is not None:
            self.grid.set("系统盘可用", f"{sys_stats.fmt_bytes(d.free_bytes)}"
                          f"（共 {sys_stats.fmt_bytes(d.total_bytes)}）")
        info = data.get("sys")
        if info is not None:
            self.grid.set("系统版本", _os_text(info))
            self.grid.set("运行时长", _fmt_uptime(info.uptime_seconds))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._plan_loaded:
            self._plan_loaded = True
            self._load_plan()
        self.auto_switch.blockSignals(True)
        self.auto_switch.setChecked(optimizer.autostart_enabled())
        self.auto_switch.blockSignals(False)

    # ------------------------------------------------------------ 通用
    def _start(self, w: TaskWorker) -> None:
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()

    def _open_settings(self, uri: str) -> None:
        try:
            os.startfile(uri)  # noqa: S606 — 只打开系统设置页
        except OSError as exc:
            notify(self, "error", "无法打开设置", f"{exc.__class__.__name__}")

    # ------------------------------------------------------------ 电源计划
    def _load_plan(self) -> None:
        self.plan_seg.setEnabled(False)
        w = TaskWorker(optimizer.active_power_plan)
        w.done.connect(self._apply_plan)
        w.failed.connect(lambda _m: self._apply_plan(("", "未知")))
        self._start(w)

    def _apply_plan(self, result) -> None:
        key, label = result
        self.plan_seg.setEnabled(True)
        if key:
            self._plan_guard = True
            self.plan_seg.setCurrentItem(key)
            self._plan_guard = False
            desc = next(d for k, _l, d in _PLANS if k == key)
            self.plan_desc.setText(desc)
        else:
            self.plan_desc.setText(f"当前方案：{label}（非系统预设）。点击上方可切换到预设方案。")

    def _on_plan_clicked(self, key: str) -> None:
        if self._plan_guard:
            return
        self.plan_seg.setEnabled(False)
        self.plan_desc.setText("正在切换…")
        w = TaskWorker(optimizer.set_power_plan, key)
        w.done.connect(self._on_plan_set)
        w.failed.connect(lambda m: self._on_plan_set((False, m)))
        self._start(w)

    def _on_plan_set(self, result) -> None:
        ok, msg = result
        notify(self, "success" if ok else "error", "电源计划", msg)
        self._append_log(f"[电源] {msg}")
        self._load_plan()

    # ------------------------------------------------------------ 开机自启
    def _on_autostart(self, on: bool) -> None:
        ok = optimizer.set_autostart(on)
        if ok:
            self.cfg.autostart = on
            self.cfg.save()
            notify(self, "success", "开机自启", "已开启" if on else "已关闭")
        else:
            self.auto_switch.blockSignals(True)
            self.auto_switch.setChecked(not on)
            self.auto_switch.blockSignals(False)
            notify(self, "error", "开机自启", "写入启动项失败，请检查权限")

    # ------------------------------------------------------------ 日志
    def _toggle_log(self) -> None:
        vis = not self.log.isVisible()
        self.log.setVisible(vis)
        self.log_toggle.setIcon(FIF.CHEVRON_DOWN_MED if vis else FIF.CHEVRON_RIGHT)

    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)
        self._log_lines += 1
        self._update_log_head()

    def _clear_log(self) -> None:
        self.log.clear()
        self._log_lines = 0
        self._update_log_head()

    def _update_log_head(self) -> None:
        self.log_count.setText(f"{self._log_lines} 行" if self._log_lines else "暂无记录")
        self.log_clear.setEnabled(self._log_lines > 0)

    # ------------------------------------------------------------ 一键优化
    def _update_run_btn(self) -> None:
        any_on = any(r.check.isChecked() for r in self._rows.values())
        if hasattr(self, "run_btn"):
            self.run_btn.setEnabled(any_on and not self._running)

    def _run(self) -> None:
        if self._running:
            return
        tasks = {k: r.check.isChecked() for k, r in self._rows.items()}
        if not any(tasks.values()):
            notify(self, "warning", "提示", "请至少勾选一项")
            return
        self._running = True
        self._t0 = time.monotonic()
        for k, r in self._rows.items():
            r.check.setEnabled(False)
            r.set_state("pending" if tasks[k] else "skipped")
        self.run_btn.setEnabled(False)
        self.run_btn.setText("优化中…")
        self.state_pill.set_state("执行中", "blue")
        self.summary.set_full_text("正在执行，请稍候…")
        self._append_log(f"— 开始优化 {time.strftime('%H:%M:%S')} —")

        w = TaskWorker(_run_pipeline, tasks, self.cfg, with_progress=True)
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_done)
        w.failed.connect(self._on_failed)
        self._start(w)

    def _on_progress(self, msg: str) -> None:
        if msg.startswith(_STEP):
            parts = msg[len(_STEP):].split("\t")
            key, state = parts[0], parts[1] if len(parts) > 1 else ""
            detail = parts[2] if len(parts) > 2 else ""
            row = self._rows.get(key)
            if row is not None:
                row.set_state(state, detail)
            return
        self._append_log(msg)

    def _finish(self) -> None:
        self._running = False
        for r in self._rows.values():
            r.check.setEnabled(True)
        self.run_btn.setText("立即优化")
        self._update_run_btn()
        self._append_log("— 优化结束 —")

    def _on_done(self, result: dict) -> None:
        ok, total = result.get("ok", 0), result.get("total", len(result.get("steps", [])))
        freed = sys_stats.fmt_bytes(result.get("freed_bytes", 0))
        secs = time.monotonic() - getattr(self, "_t0", time.monotonic())
        all_ok = ok == total
        self.state_pill.set_state("已完成" if all_ok else "部分失败",
                                  "green" if all_ok else "amber")
        self.summary.set_full_text(
            f"上次优化：{ok} / {total} 项成功 · 释放 {freed} · 用时 {math.ceil(secs)} 秒 · "
            f"{time.strftime('%H:%M')}"
        )
        notify(self, "success" if all_ok else "warning", "优化完成",
               f"{ok} / {total} 项成功，共释放 {freed}")
        self._finish()
        if self._rows["power"].check.isChecked():
            self._load_plan()

    def _on_failed(self, msg: str) -> None:
        for r in self._rows.values():
            if r.icon._state in ("pending", "running"):
                r.set_state("failed", "未完成")
        self.state_pill.set_state("失败", "red")
        self.summary.set_full_text(f"优化失败：{msg}")
        self._append_log(f"优化失败：{msg}")
        notify(self, "error", "优化失败", msg)
        self._finish()
