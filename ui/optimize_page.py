"""系统优化页：健康概览 + 一键优化 + 电源计划 + 系统设置 + 更多工具。

布局（自上而下）
----------------
1. 健康概览：健康分圆环、内存 / 系统盘 / 临时文件 / 启动项指标、
   「立即优化」主按钮与上次优化结果。
2. 一键优化：可勾选的任务卡片（图标、说明、预计效果），运行时逐项显示状态，
   结束后给出结果条；执行日志可折叠。
3. 电源计划（三个单选卡片）与系统设置（开机自启、Windows 自动更新策略）。
4. 更多工具：启动项 / 空间分析 / 清理记录 / Windows 存储设置 / 启动应用设置。

所有可能阻塞的调用（powercfg、注册表、目录扫描、文件清理）都放在 ``TaskWorker``
后台线程；转圈动画只在运行且可见时计时。
"""
from __future__ import annotations

import math
import os
import time
from threading import Event

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Signal, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QFont, QFontMetricsF
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QSizePolicy,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, StrongBodyLabel, SubtitleLabel, PrimaryPushButton,
    PushButton, TransparentPushButton, TransparentToolButton, SwitchButton,
    PlainTextEdit, ProgressBar, IndicatorPosition, FluentIcon as FIF, qconfig,
    MessageBox, InfoBarIcon, IconWidget, isDarkTheme,
)
from qfluentwidgets.common.icon import drawIcon

from core import optimizer, sys_stats, update_policy, memory_cleaner
from core.config import get_settings
from ui import theme
from ui.common import BasePage, Card, StatusPill, TaskWorker, notify, hline
from ui.clean_page import ElidedCaption, ElidedBody, muted
from ui.widgets.components import ValueLabel, num_font, status_spec

_STEP = "\x00step\t"

# key, 标题, 说明, 图标, 颜色令牌, 默认勾选
_TASKS = (
    ("memory", "释放内存", "裁剪进程工作集并清理待机列表，不结束任何进程",
     FIF.SPEED_OFF, "CHART_MEM", True),
    ("temp", "清理临时文件", "用户与系统临时文件、缩略图缓存，删除后按需重建",
     FIF.BROOM, "CHART_DISK", True),
    ("dns", "刷新 DNS 缓存", "网页打不开或域名解析异常时可修复",
     FIF.GLOBE, "CHART_NET_DOWN", True),
    ("power", "切换高性能电源", "减少降频与卡顿；笔记本会增加耗电",
     FIF.POWER_BUTTON, "CHART_NET_UP", False),
)

# key, 名称, 说明, 图标, 颜色令牌
_PLANS = (
    ("balanced", "平衡", "按需提升性能，兼顾能耗与发热，适合日常使用",
     FIF.SPEED_MEDIUM, "CHART_CPU"),
    ("high", "高性能", "保持较高频率，减少降频与卡顿；笔记本耗电更快",
     FIF.SPEED_HIGH, "CHART_NET_UP"),
    ("saver", "节能", "降低性能以延长续航，适合外出使用电池时",
     FIF.LEAF, "GREEN"),
)

_TEMP_RESCAN_S = 300


def _run_pipeline(tasks: dict, cfg, progress) -> dict:
    """后台线程中执行：日志与步骤状态都通过 progress(str) 送回界面线程。"""
    return optimizer.run_optimization(
        tasks, cfg, log=progress,
        step=lambda key, state, detail="": progress(f"{_STEP}{key}\t{state}\t{detail}"),
    )


def _probe() -> dict:
    """后台线程：读取注册表等状态（开机自启、更新策略、管理员、启动项、上次优化）。"""
    out: dict = {"autostart": optimizer.autostart_enabled(),
                 "admin": memory_cleaner.is_admin(),
                 "startup": optimizer.startup_counts(),
                 "last": optimizer.last_run()}
    try:
        out["policy"] = update_policy.update_policy_state()
    except OSError as exc:
        out["policy_error"] = str(exc) or exc.__class__.__name__
    return out


def _fmt_when(ts: float) -> str:
    lt = time.localtime(ts)
    now = time.localtime()
    day = time.strftime("%Y%m%d", lt)
    if day == time.strftime("%Y%m%d", now):
        prefix = "今天"
    elif day == time.strftime("%Y%m%d", time.localtime(time.time() - 86400)):
        prefix = "昨天"
    elif lt.tm_year == now.tm_year:
        prefix = f"{lt.tm_mon} 月 {lt.tm_mday} 日"
    else:
        prefix = f"{lt.tm_year} 年 {lt.tm_mon} 月 {lt.tm_mday} 日"
    return f"{prefix} {time.strftime('%H:%M', lt)}"


def _split(text: str) -> tuple[str, str]:
    num, _, unit = text.partition(" ")
    return num, unit


def _soft(token: str) -> QColor:
    c = QColor(theme.color(token) if not token.startswith("#") else token)
    c.setAlpha(52 if isDarkTheme() else 30)
    return c


# ================================================================ 小部件
class IconBadge(QWidget):
    """圆角浅色底 + 彩色 Fluent 图标，颜色在绘制时按主题解析。"""

    def __init__(self, icon, token: str, size: int = 36, parent=None):
        super().__init__(parent)
        self._icon, self._token = icon, token
        self.setFixedSize(size, size)

    def set_token(self, token: str) -> None:
        self._token = token
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(_soft(self._token))
        p.drawRoundedRect(r, 8, 8)
        s = round(r.width() * 0.5)
        ir = QRectF((r.width() - s) / 2, (r.height() - s) / 2, s, s)
        drawIcon(self._icon, p, ir, fill=theme.color(self._token))
        p.end()


class StepIcon(QWidget):
    """自绘步骤状态：idle / pending / running / done / failed / skipped。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self._state = "idle"
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._spin)
        qconfig.themeChanged.connect(self.update)

    @property
    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        self._state = state
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        if self._state == "running" and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._sync_timer()

    def hideEvent(self, e) -> None:  # noqa: N802
        super().hideEvent(e)
        self._timer.stop()

    def _spin(self) -> None:
        self._angle = (self._angle + 24) % 360
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1.5, 1.5, 13, 13)
        st = self._state
        if st in ("idle", "pending"):
            pen = QPen(QColor(theme.TEXT_FAINT))
            pen.setWidthF(1.5)
            pen.setStyle(Qt.DotLine if st == "pending" else Qt.SolidLine)
            p.setPen(pen)
            p.drawEllipse(r)
        elif st == "skipped":
            pen = QPen(QColor(theme.TEXT_FAINT))
            pen.setWidthF(1.6)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(5, 8), QPointF(11, 8))
        elif st == "running":
            pen = QPen(QColor(theme.TRACK))
            pen.setWidthF(2.0)
            p.setPen(pen)
            p.drawEllipse(r)
            pen.setColor(QColor(theme.accent()))
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(r, int(-self._angle * 16), 100 * 16)
        elif st == "warning":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.AMBER))
            p.drawEllipse(QRectF(0.5, 0.5, 15, 15))
            pen = QPen(QColor("#FFFFFF"), 1.8)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(8, 4.6), QPointF(8, 8.8))
            p.drawPoint(QPointF(8, 11.4))
        else:
            ok = st == "done"
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.GREEN if ok else theme.RED))
            p.drawEllipse(QRectF(0.5, 0.5, 15, 15))
            pen = QPen(QColor("#FFFFFF"))
            pen.setWidthF(1.7)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            if ok:
                p.drawPolyline([QPointF(4.6, 8.2), QPointF(7.1, 10.7), QPointF(11.6, 5.8)])
            else:
                p.drawLine(QPointF(5.5, 5.5), QPointF(10.5, 10.5))
                p.drawLine(QPointF(10.5, 5.5), QPointF(5.5, 10.5))
        p.end()


class HealthRing(QWidget):
    """健康分圆环：轨道 + 状态色弧线 + 中心大号分数。"""

    def __init__(self, size: int = 116, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._score: int | None = None
        self._token = "TEXT_FAINT"
        qconfig.themeChanged.connect(self.update)

    def set_score(self, score: int | None, token: str) -> None:
        if (score, token) == (self._score, self._token):
            return
        self._score, self._token = score, token
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = 9.0
        r = QRectF(self.rect()).adjusted(w / 2 + 1, w / 2 + 1, -w / 2 - 1, -w / 2 - 1)
        pen = QPen(QColor(theme.TRACK))
        pen.setWidthF(w)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(r)
        if self._score is not None:
            pen.setColor(QColor(theme.color(self._token)))
            p.setPen(pen)
            span = -int(360 * 16 * max(self._score, 1) / 100)
            p.drawArc(r, 90 * 16, span)
        # 中心：大号分数 + 小号「分」
        text = "—" if self._score is None else str(self._score)
        vf = num_font(34, QFont.Weight.DemiBold)
        uf = num_font(12)
        fv, fu = QFontMetricsF(vf), QFontMetricsF(uf)
        wv = fv.horizontalAdvance(text)
        wu = fu.horizontalAdvance("分") if self._score is not None else 0
        x = (self.width() - wv - wu - 2) / 2
        base = self.height() / 2 + fv.capHeight() / 2 - 2
        p.setFont(vf)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QPointF(x, base), text)
        if self._score is not None:
            p.setFont(uf)
            p.setPen(QColor(theme.TEXT_SUB))
            p.drawText(QPointF(x + wv + 2, base), "分")
        p.setFont(num_font(11))
        p.setPen(QColor(theme.TEXT_FAINT))
        p.drawText(QRectF(0, base + 6, self.width(), 16), Qt.AlignHCenter | Qt.AlignTop, "健康分")
        p.end()


class _Tile(QWidget):
    """可点击的圆角块：悬停 / 选中 / 键盘焦点 / 禁用态都在 paintEvent 里按主题绘制。

    mark: "" 无指示；"check" 右上角勾选框；"radio" 右侧单选圈；"chevron" / "link" 右侧箭头。
    """

    clicked = Signal()

    def __init__(self, mark: str = "", parent=None):
        super().__init__(parent)
        self._mark = mark
        self._hover = False
        self._selected = False
        self._kbd_focus = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        qconfig.themeChanged.connect(self.update)

    def is_selected(self) -> bool:
        return self._selected

    def set_selected(self, on: bool) -> None:
        if on != self._selected:
            self._selected = on
            self.update()

    # 交互
    def enterEvent(self, e) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def focusInEvent(self, e) -> None:  # noqa: N802
        self._kbd_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:  # noqa: N802
        self._kbd_focus = False
        self.update()
        super().focusOutEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit()
            e.accept()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e) -> None:  # noqa: N802
        super().changeEvent(e)
        self.update()

    # 绘制
    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        acc = QColor(theme.accent())
        enabled = self.isEnabled()
        if self._selected:
            bg = QColor(acc)
            bg.setAlpha(34 if isDarkTheme() else 18)
            border = QColor(acc)
            if not enabled:
                border.setAlpha(110)
        else:
            bg = QColor(theme.CARD_ALT)
            if self._hover and enabled:
                bg = QColor(theme.TRACK)
            border = QColor(theme.BORDER_STRONG if self._hover and enabled else theme.BORDER)
        p.setPen(QPen(border, 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(r, 8, 8)
        if self._kbd_focus and self.hasFocus():
            pen = QPen(acc, 2.0)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 7, 7)
        self._paint_mark(p, acc, enabled)
        p.end()

    def _mark_rect(self) -> QRectF:
        if self._mark == "check":
            return QRectF(self.width() - 32, 14, 18, 18)
        return QRectF(self.width() - 32, (self.height() - 18) / 2, 18, 18)

    def _paint_mark(self, p: QPainter, acc: QColor, enabled: bool) -> None:
        m = self._mark
        if not m:
            return
        r = self._mark_rect()
        if m == "check":
            if self._selected:
                fill = QColor(acc)
                if not enabled:
                    fill.setAlpha(140)
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(r, 5, 5)
                pen = QPen(QColor("#FFFFFF"), 1.8)
                pen.setCapStyle(Qt.RoundCap)
                pen.setJoinStyle(Qt.RoundJoin)
                p.setPen(pen)
                x, y = r.left(), r.top()
                p.drawPolyline([QPointF(x + 4.8, y + 9.3), QPointF(x + 7.8, y + 12.2),
                                QPointF(x + 13.2, y + 6.4)])
            else:
                p.setPen(QPen(QColor(theme.TEXT_FAINT), 1.3))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        elif m == "radio":
            if self._selected:
                p.setPen(Qt.NoPen)
                p.setBrush(acc)
                p.drawEllipse(r)
                p.setBrush(QColor("#FFFFFF"))
                p.drawEllipse(r.center(), 4, 4)
            else:
                p.setPen(QPen(QColor(theme.TEXT_FAINT), 1.3))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(r.adjusted(0.5, 0.5, -0.5, -0.5))
        else:
            icon = FIF.CHEVRON_RIGHT_MED if m == "chevron" else FIF.LINK
            s = 12 if m == "chevron" else 14
            ir = QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s)
            drawIcon(icon, p, ir, fill=theme.TEXT_FAINT if not self._hover else theme.TEXT_SUB)


class _TaskTile(_Tile):
    """一键优化的一项：图标 · 名称 · 说明 · 预计效果 / 运行状态。"""

    def __init__(self, key, title, desc, icon, token, checked, parent=None):
        super().__init__("check", parent)
        self.key = key
        self.set_selected(checked)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(0)
        self.badge = IconBadge(icon, token, 36)
        lay.addWidget(self.badge, 0, Qt.AlignLeft)
        lay.addSpacing(10)
        self.title = StrongBodyLabel(title)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setMinimumWidth(0)
        lay.addWidget(self.title)
        lay.addSpacing(2)
        self.desc = muted(CaptionLabel(desc))
        self.desc.setWordWrap(True)
        self.desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        lay.addWidget(self.desc)
        lay.addStretch(1)
        lay.addSpacing(10)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.icon = StepIcon()
        self.icon.hide()
        foot.addWidget(self.icon, 0, Qt.AlignVCenter)
        self.effect = ElidedCaption("")
        foot.addWidget(self.effect, 1)
        lay.addLayout(foot)
        self._estimate = ""
        self._status = "idle"
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._paint_effect()

    def set_estimate(self, text: str) -> None:
        self._estimate = text
        if self._status == "idle":
            self._paint_effect()

    def _paint_effect(self) -> None:
        self.effect.set_full_text(self._estimate)
        self.effect.setTextColor(QColor(theme._LIGHT["TEXT_SUB"]), QColor(theme._DARK["TEXT_SUB"]))  # noqa: SLF001

    def set_state(self, state: str, detail: str = "") -> None:
        self._status = state
        self.icon.set_state(state)
        if state == "idle":
            self.icon.hide()
            self._paint_effect()
            return
        self.icon.show()
        text = {
            "pending": "等待执行",
            "running": "正在执行…",
            "skipped": "本次跳过",
        }.get(state, detail or ("已完成" if state == "done" else "失败"))
        self.effect.set_full_text(text)
        if state == "failed":
            self.effect.setTextColor(QColor(theme._LIGHT["RED"]), QColor(theme._DARK["RED"]))  # noqa: SLF001
        elif state == "done":
            self.effect.setTextColor(QColor(theme._LIGHT["GREEN"]), QColor(theme._DARK["GREEN"]))  # noqa: SLF001
        elif state == "running":
            self.effect.setTextColor(QColor(theme._LIGHT["TEXT"]), QColor(theme._DARK["TEXT"]))  # noqa: SLF001
        else:
            muted(self.effect)

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return max(150, super().heightForWidth(w))


class _PlanTile(_Tile):
    """电源计划单选项：图标 · 名称 + 说明 · 单选圈。"""

    def __init__(self, key, title, desc, icon, token, parent=None):
        super().__init__("radio", parent)
        self.key = key
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 44, 10)
        lay.setSpacing(12)
        lay.addWidget(IconBadge(icon, token, 32), 0, Qt.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(StrongBodyLabel(title))
        self.current = StatusPill("当前", "blue")
        self.current.hide()
        head.addWidget(self.current, 0, Qt.AlignVCenter)
        head.addStretch(1)
        texts.addLayout(head)
        d = muted(ElidedCaption(desc))
        texts.addWidget(d)
        lay.addLayout(texts, 1)
        self.setFixedHeight(62)

    def set_current(self, on: bool) -> None:
        self.set_selected(on)
        self.current.setVisible(on)


class _ToolTile(_Tile):
    """更多工具入口：图标 · 名称 + 说明 · 箭头（页内跳转）或链接（打开系统设置）。"""

    def __init__(self, title, desc, icon, token, external=False, parent=None):
        super().__init__("link" if external else "chevron", parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 40, 10)
        lay.setSpacing(12)
        lay.addWidget(IconBadge(icon, token, 32), 0, Qt.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(ElidedBody(title))
        texts.addWidget(muted(ElidedCaption(desc)))
        lay.addLayout(texts, 1)
        self.setFixedHeight(60)
        self.setToolTip(desc)


class _Metric(QWidget):
    """健康概览里的指标：小标签 · 大数值+小单位 · 说明。"""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(muted(CaptionLabel(label)))
        self.value = ValueLabel("—", "", size=22)
        lay.addWidget(self.value)
        self.sub = ElidedCaption("")
        self.sub.setTextColor(QColor(theme._LIGHT["TEXT_FAINT"]), QColor(theme._DARK["TEXT_FAINT"]))  # noqa: SLF001
        lay.addWidget(self.sub)
        # 指标可以压缩，避免整页最小宽度被撑住（窗口变窄时只挤指标而不是裁切内容）
        self.setMinimumWidth(84)
        self.value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def set(self, value: str, unit: str = "", sub: str = "", color: str = "TEXT") -> None:
        self.value.set_value(value, unit)
        self.value.set_color(color)
        self.sub.set_full_text(sub)


class _Banner(QWidget):
    """结果条：浅色状态底 + 状态图标 + 文本。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._token = "GREEN"
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(10)
        self.icon = StepIcon()
        lay.addWidget(self.icon, 0, Qt.AlignVCenter)
        self.title = StrongBodyLabel("")
        lay.addWidget(self.title, 0, Qt.AlignVCenter)
        self.text = ElidedBody("")
        lay.addWidget(self.text, 1)
        qconfig.themeChanged.connect(self.update)

    def set(self, state: str, title: str, text: str) -> None:
        self._token = {"done": "GREEN", "failed": "RED"}.get(state, "AMBER")
        self.icon.set_state({"done": "done", "failed": "failed"}.get(state, "warning"))
        self.title.setText(title)
        self.text.set_full_text(text)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.color(self._token + "_SOFT")))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        p.end()


def _section(text: str) -> QWidget:
    lab = StrongBodyLabel(text)
    f = lab.font()
    f.setPixelSize(15)
    lab.setFont(f)
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(2, 6, 0, 0)
    lay.addWidget(lab)
    lay.addStretch(1)
    return box


# ================================================================ 页面
class OptimizePage(BasePage):
    def __init__(self, parent=None):
        super().__init__("optimizePage", "系统优化",
                         "评估系统状态，选择优化项目并管理电源计划", parent)
        self.cfg = get_settings()
        self._workers: list[TaskWorker] = []
        self._tiles: dict[str, _TaskTile] = {}
        self._plan_tiles: dict[str, _PlanTile] = {}
        self._running = False
        self._plan_busy = False
        self._plan_key = ""
        self._plan_loaded = False
        self._policy_busy = False
        self._log_lines = 0
        self._layout_mode = None
        # 健康指标
        self._mem_pct: float | None = None
        self._disk_free_pct: float | None = None
        self._temp_bytes: int | None = None
        self._temp_scanning = False
        self._stop_scan = Event()
        self._temp_scanned_at = float("-inf")
        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(250)
        self._check_timer.timeout.connect(self._check_when_visible)
        self._startup: tuple[int, int] | None = None
        self._last: dict | None = None
        self._probe_busy = False
        self._done_steps = 0
        self._total_steps = 0
        self.refresh_btn = PushButton(FIF.SYNC, "重新评估")
        self.refresh_btn.setToolTip("重新读取启动项、临时文件、电源计划和系统策略")
        self.refresh_btn.clicked.connect(self._refresh_snapshot)
        self.actions.addWidget(self.refresh_btn)

        self.vbox.addWidget(self._build_hero())
        self.vbox.addWidget(self._build_run_card())

        self.vbox.addWidget(_section("电源与系统"))
        self.mid_grid = QGridLayout()
        self.mid_grid.setHorizontalSpacing(16)
        self.mid_grid.setVerticalSpacing(16)
        self.power_card = self._build_power_card()
        self.system_card = self._build_system_card()
        self.vbox.addLayout(self.mid_grid)

        self.vbox.addWidget(_section("更多工具"))
        self.tools_grid = QGridLayout()
        self.tools_grid.setHorizontalSpacing(12)
        self.tools_grid.setVerticalSpacing(12)
        self._tool_tiles = self._build_tools()
        self.vbox.addLayout(self.tools_grid)

        self._relayout(force=True)
        self._update_selection()
        self._refresh_health()

    # ------------------------------------------------------------ 构建：健康概览
    def _build_hero(self) -> Card:
        card = Card(padding=22)
        self.hero = card
        row = QHBoxLayout()
        row.setSpacing(24)
        self.ring = HealthRing(116)
        self.ring.setToolTip("健康分根据内存占用、系统盘剩余空间、临时文件与启动项数量粗略估算")
        row.addWidget(self.ring, 0, Qt.AlignVCenter)

        mid = QVBoxLayout()
        mid.setSpacing(4)
        self.hero_title = SubtitleLabel("正在评估系统状态…")
        mid.addWidget(self.hero_title)
        self.hero_reason = muted(ElidedCaption("根据内存、系统盘、临时文件与启动项估算"))
        mid.addWidget(self.hero_reason)
        mid.addSpacing(10)
        self.metric_grid = QGridLayout()
        self.metric_grid.setHorizontalSpacing(24)
        self.metric_grid.setVerticalSpacing(12)
        self.m_mem = _Metric("内存占用")
        self.m_disk = _Metric("系统盘可用")
        self.m_temp = _Metric("临时文件")
        self.m_start = _Metric("开机启动项")
        self._metrics = [self.m_mem, self.m_disk, self.m_temp, self.m_start]
        mid.addLayout(self.metric_grid)
        row.addLayout(mid, 1)

        act = QVBoxLayout()
        act.setSpacing(6)
        act.addStretch(1)
        self.run_btn = PrimaryPushButton(FIF.SPEED_HIGH, "立即优化")
        self.run_btn.setMinimumSize(176, 40)
        self.run_btn.clicked.connect(self._run)
        act.addWidget(self.run_btn, 0, Qt.AlignRight)
        self.run_hint = muted(CaptionLabel(""))
        self.run_hint.setAlignment(Qt.AlignRight)
        act.addWidget(self.run_hint, 0, Qt.AlignRight)
        act.addSpacing(8)
        self.last_label = muted(ElidedCaption("尚未执行过一键优化"))
        self.last_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        act.addWidget(self.last_label)
        self.last_detail = muted(ElidedCaption(""))
        self.last_detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.last_detail.hide()
        act.addWidget(self.last_detail)
        act.addStretch(1)
        act_w = QWidget()
        act_w.setLayout(act)
        act_w.setMinimumWidth(168)
        act_w.setMaximumWidth(220)
        act_w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        row.addWidget(act_w)
        card.body.addLayout(row)
        return card

    # ------------------------------------------------------------ 构建：一键优化
    def _build_run_card(self) -> Card:
        card = Card("一键优化", "点击卡片选择项目", icon=FIF.SPEED_HIGH)
        self.run_card = card
        self.sel_label = muted(CaptionLabel(""))
        card.head_right.addWidget(self.sel_label, 0, Qt.AlignVCenter)
        self.state_pill = StatusPill("就绪", "gray")
        card.head_right.addWidget(self.state_pill, 0, Qt.AlignVCenter)

        self.task_grid = QGridLayout()
        self.task_grid.setHorizontalSpacing(12)
        self.task_grid.setVerticalSpacing(12)
        for key, title, desc, icon, token, on in _TASKS:
            tile = _TaskTile(key, title, desc, icon, token, on)
            tile.clicked.connect(lambda t=tile: self._toggle_task(t))
            self._tiles[key] = tile
        self._tiles["dns"].set_estimate("约 1 秒 · 立即生效")
        self._tiles["power"].set_estimate("正在读取当前方案…")
        self._tiles["memory"].set_estimate("立即生效 · 不影响运行中的程序")
        self._tiles["temp"].set_estimate("正在估算可清理体积…")
        card.body.addLayout(self.task_grid)

        self.progress = ProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        card.body.addWidget(self.progress)
        self.banner = _Banner()
        self.banner.hide()
        card.body.addWidget(self.banner)

        # 可折叠日志
        card.body.addWidget(hline())
        log_head = QHBoxLayout()
        log_head.setSpacing(6)
        self.log_toggle = TransparentPushButton(FIF.CHEVRON_RIGHT_MED, "执行日志")
        self.log_toggle.clicked.connect(self._toggle_log)
        log_head.addWidget(self.log_toggle)
        self.log_count = muted(CaptionLabel(""))
        log_head.addWidget(self.log_count)
        log_head.addStretch(1)
        self.log_copy = TransparentPushButton(FIF.COPY, "复制日志")
        self.log_copy.clicked.connect(self._copy_log)
        log_head.addWidget(self.log_copy)
        self.log_clear = TransparentToolButton(FIF.DELETE)
        self.log_clear.setToolTip("清空日志")
        self.log_clear.setAccessibleName("清空日志")
        self.log_clear.clicked.connect(self._clear_log)
        log_head.addWidget(self.log_clear)
        card.body.addLayout(log_head)

        self.log = PlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(180)
        self.log.setPlaceholderText("执行优化后，这里会逐行显示每一步的结果…")
        self.log.hide()
        card.body.addWidget(self.log)
        self._update_log_head()
        return card

    # ------------------------------------------------------------ 构建：电源计划
    def _build_power_card(self) -> Card:
        card = Card("电源计划", icon=FIF.POWER_BUTTON)
        card.set_hint("正在读取…")
        for key, title, desc, icon, token in _PLANS:
            tile = _PlanTile(key, title, desc, icon, token)
            tile.clicked.connect(lambda k=key: self._on_plan_clicked(k))
            self._plan_tiles[key] = tile
            card.body.addWidget(tile)
        card.body.setSpacing(8)
        card.body.addStretch(1)
        return card

    # ------------------------------------------------------------ 构建：系统设置
    def _build_system_card(self) -> Card:
        card = Card("系统设置", icon=FIF.SETTING)

        # 开机自启（本应用）
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(IconBadge(FIF.HOME, "CHART_CPU", 32), 0, Qt.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(StrongBodyLabel("开机自启 Nebula Monitor"))
        d = muted(CaptionLabel("登录 Windows 后在托盘中静默运行，仅写入当前用户的启动项"))
        d.setWordWrap(True)
        texts.addWidget(d)
        row.addLayout(texts, 1)
        self.auto_switch = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
        self.auto_switch.setOnText("开")
        self.auto_switch.setOffText("关")
        self.auto_switch.setChecked(bool(self.cfg.autostart))
        self.auto_switch.setEnabled(False)
        self.auto_switch.checkedChanged.connect(self._on_autostart)
        row.addWidget(self.auto_switch, 0, Qt.AlignVCenter)
        card.body.addLayout(row)
        card.body.addWidget(hline())

        # Windows 自动更新策略（系统级）
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(IconBadge(FIF.UPDATE, "AMBER", 32), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(StrongBodyLabel("Windows 自动更新"))
        head.addWidget(StatusPill("系统级 · 需管理员", "amber"), 0, Qt.AlignVCenter)
        head.addStretch(1)
        col.addLayout(head)
        exp = muted(CaptionLabel(
            "通过本机组策略停止自动下载与安装更新（包括安全更新），仍可在 Windows 更新中手动检查。"
            "修改前的原值会被备份，可随时在此恢复。"))
        exp.setWordWrap(True)
        col.addWidget(exp)
        col.addSpacing(4)

        st = QHBoxLayout()
        st.setSpacing(8)
        self.policy_icon = StepIcon()
        st.addWidget(self.policy_icon, 0, Qt.AlignVCenter)
        self.policy_status = BodyLabel("正在读取更新策略…")
        self.policy_status.setWordWrap(True)
        st.addWidget(self.policy_status, 1)
        col.addLayout(st)

        self.policy_reason = QWidget()
        rl = QHBoxLayout(self.policy_reason)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        ic = IconWidget(InfoBarIcon.WARNING)
        ic.setFixedSize(14, 14)
        rl.addWidget(ic, 0, Qt.AlignTop)
        self.policy_reason_text = muted(CaptionLabel(""))
        self.policy_reason_text.setWordWrap(True)
        rl.addWidget(self.policy_reason_text, 1)
        self.policy_reason.hide()
        col.addWidget(self.policy_reason)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.policy_btn = PushButton("禁用自动更新")
        self.policy_btn.setEnabled(False)
        self.policy_btn.clicked.connect(self._toggle_windows_updates)
        btns.addWidget(self.policy_btn)
        open_wu = TransparentPushButton(FIF.LINK, "打开 Windows 更新")
        open_wu.clicked.connect(lambda: self._open_settings("ms-settings:windowsupdate"))
        btns.addWidget(open_wu)
        btns.addStretch(1)
        col.addSpacing(4)
        col.addLayout(btns)
        row.addLayout(col, 1)
        card.body.addLayout(row)
        card.body.addStretch(1)
        return card

    # ------------------------------------------------------------ 构建：更多工具
    def _build_tools(self) -> list[_ToolTile]:
        items = (
            ("管理启动项", "启用或停用开机自动运行的程序", FIF.APPLICATION, "CHART_CPU",
             False, lambda: self._goto("startup")),
            ("空间分析", "找出占用磁盘空间最多的文件夹", FIF.PIE_SINGLE, "CHART_DISK",
             False, lambda: self._goto("storage")),
            ("清理记录", "查看历次内存与磁盘清理的结果", FIF.HISTORY, "CHART_MEM",
             False, lambda: self._goto("history")),
            ("Windows 存储设置", "存储感知与临时文件（系统设置）", FIF.FOLDER, "CHART_NET_DOWN",
             True, lambda: self._open_settings("ms-settings:storagesense")),
            ("启动应用设置", "在系统设置中管理启动应用", FIF.SETTING, "GREEN",
             True, lambda: self._open_settings("ms-settings:startupapps")),
        )
        tiles = []
        for title, desc, icon, token, ext, fn in items:
            t = _ToolTile(title, desc, icon, token, ext)
            t.clicked.connect(fn)
            tiles.append(t)
        return tiles

    # ------------------------------------------------------------ 响应式布局
    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self, force: bool = False) -> None:
        # 用本页宽度而不是 viewport：滚动区在初次布局时 viewport 可能还是 0
        w = max(self.width(), self.viewport().width()) - 64
        mode = (
            4 if w >= 960 else 2,                         # 四项任务避免单卡落在第三行
            w >= 960,                                      # 电源 / 系统设置并排
            5 if w >= 1180 else (3 if w >= 760 else 2),    # 工具列数
            4 if w >= 890 else 2,                          # 指标列数
        )
        if mode == self._layout_mode and not force:
            return
        self._layout_mode = mode
        task_cols, side, tool_cols, metric_cols = mode

        def place(grid: QGridLayout, widgets, cols):
            for wdg in widgets:
                grid.removeWidget(wdg)
            for c in range(6):
                grid.setColumnStretch(c, 0)
            for i, wdg in enumerate(widgets):
                grid.addWidget(wdg, i // cols, i % cols)
            for c in range(cols):
                grid.setColumnStretch(c, 1)

        place(self.task_grid, list(self._tiles.values()), task_cols)
        place(self.tools_grid, self._tool_tiles, tool_cols)
        place(self.metric_grid, self._metrics, metric_cols)
        for c in range(6):
            self.metric_grid.setColumnMinimumWidth(c, 0)
        for c in range(metric_cols):
            self.metric_grid.setColumnStretch(c, 1)
            self.metric_grid.setColumnMinimumWidth(c, 96)
        for wdg in (self.power_card, self.system_card):
            self.mid_grid.removeWidget(wdg)
        self.mid_grid.setColumnStretch(0, 0)
        self.mid_grid.setColumnStretch(1, 0)
        if side:
            self.mid_grid.addWidget(self.power_card, 0, 0)
            self.mid_grid.addWidget(self.system_card, 0, 1)
            self.mid_grid.setColumnStretch(0, 2)
            self.mid_grid.setColumnStretch(1, 3)
        else:
            self.mid_grid.addWidget(self.power_card, 0, 0)
            self.mid_grid.addWidget(self.system_card, 1, 0)
            self.mid_grid.setColumnStretch(0, 1)

    # ------------------------------------------------------------ 页面契约
    def update_data(self, data: dict) -> None:
        mem = data.get("mem")
        if mem is not None:
            self._mem_pct = float(mem.percent)
            self.m_mem.set(f"{mem.percent:.0f}", "%",
                           f"{sys_stats.fmt_bytes(mem.used_bytes)} / {sys_stats.fmt_bytes(mem.total_bytes)}",
                           status_spec(mem.percent))
            if not self._running:
                self._tiles["memory"].set_estimate(
                    f"当前占用 {mem.percent:.0f}% · 立即生效")
        disks = data.get("disks") or []
        sysdrive = os.environ.get("SystemDrive", "C:").upper()
        d = next((x for x in disks if x.mount.upper().startswith(sysdrive)),
                 disks[0] if disks else None)
        if d is not None and d.total_bytes:
            free_pct = d.free_bytes * 100.0 / d.total_bytes
            self._disk_free_pct = free_pct
            num, unit = _split(sys_stats.fmt_bytes(d.free_bytes))
            color = "RED" if free_pct < 10 else ("AMBER" if free_pct < 20 else "TEXT")
            self.m_disk.set(num, unit, f"剩余 {free_pct:.0f}% · 共 {sys_stats.fmt_bytes(d.total_bytes)}",
                            color)
        self._refresh_health()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._relayout(force=True)
        self._check_timer.start()

    def _check_when_visible(self):
        if not self.isVisible() or self._running or self._stop_scan.is_set():
            return
        if not self._plan_loaded:
            self._plan_loaded = True
            self._load_plan()
        self._run_probe()
        if not self._running and time.monotonic() - self._temp_scanned_at > _TEMP_RESCAN_S:
            self._scan_temp()

    def can_release(self) -> bool:
        """主窗口回收空闲页面前询问：优化、切换电源、改策略或自启写入进行中时不可回收。"""
        return not (self._running or self._plan_busy or self._policy_busy
                    or self._autostart_busy() or self._workers)

    def shutdown(self) -> None:
        self._check_timer.stop()
        self._stop_scan.set()

    # ------------------------------------------------------------ 通用
    def _start(self, w: TaskWorker) -> TaskWorker:
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.finished.connect(w.deleteLater)
        w.start()
        return w

    def _goto(self, route: str) -> None:
        win = self.window()
        if hasattr(win, "goto"):
            win.goto(route)

    def _open_settings(self, uri: str) -> None:
        try:
            os.startfile(uri)  # noqa: S606 — 只打开系统设置页
        except OSError as exc:
            notify(self, "error", "无法打开设置", f"{exc.__class__.__name__}")

    # ------------------------------------------------------------ 健康概览
    def _refresh_snapshot(self) -> None:
        self._check_timer.stop()
        self._plan_loaded = True
        self._run_probe()
        self._scan_temp()
        self._load_plan()

    def _sync_refresh(self) -> None:
        reading = self._probe_busy or self._temp_scanning or self._plan_busy
        self.refresh_btn.setEnabled(not (reading or self._running or self._policy_busy
                                         or self._autostart_busy()))
        self.refresh_btn.setText("评估中…" if reading else "重新评估")

    def _run_probe(self) -> None:
        if self._probe_busy:
            return
        self._probe_busy = True
        self._sync_refresh()
        w = TaskWorker(_probe)
        w.done.connect(self._on_probe)
        w.failed.connect(self._probe_failed)
        self._start(w)

    def _probe_failed(self, message: str) -> None:
        self._probe_busy = False
        self._startup = None
        self.m_start.set("—", "", "读取失败")
        self._sync_refresh()
        self._refresh_health()
        notify(self, "warning", "无法读取部分系统状态", message)

    def _on_probe(self, r: dict) -> None:
        self._probe_busy = False
        self._sync_refresh()
        # 开机自启
        if not self._autostart_busy():
            self.auto_switch.blockSignals(True)
            self.auto_switch.setChecked(bool(r.get("autostart")))
            self.auto_switch.blockSignals(False)
            self.auto_switch.setEnabled(True)
        # 启动项
        en, total = r.get("startup", (-1, -1))
        if en >= 0:
            self._startup = (en, total)
            color = "AMBER" if en > 8 else "TEXT"
            self.m_start.set(str(en), "项", f"已启用 · 共 {total} 项", color)
        else:
            self._startup = None
            self.m_start.set("—", "", "无法读取")
        # 上次优化
        if not self._running:
            self._last = r.get("last")
            self._show_last()
        # 更新策略
        self._is_admin = bool(r.get("admin"))
        if not self._policy_busy:
            self._apply_policy(r.get("policy"), r.get("policy_error"))
        self._refresh_health()

    def _show_last(self) -> None:
        last = self._last
        if not last:
            self.last_label.set_full_text("尚未执行过一键优化")
            self.last_detail.hide()
            return
        freed = sys_stats.fmt_bytes(int(last.get("freed_bytes", 0)))
        ok, total = last.get("ok", 0), last.get("total", 0)
        self.last_label.set_full_text(f"上次优化：{_fmt_when(last['time'])}")
        self.last_detail.set_full_text(f"{ok} / {total} 项成功 · 释放 {freed}")
        self.last_detail.show()

    def _scan_temp(self) -> None:
        if self._temp_scanning or self._stop_scan.is_set():
            return
        self._temp_scanning = True
        self._sync_refresh()
        if self._temp_bytes is None:
            self.m_temp.set("…", "", "正在扫描")
        w = TaskWorker(optimizer.temp_size, cancel=self._stop_scan)
        w.done.connect(self._on_temp)
        w.failed.connect(lambda _m: self._on_temp(None))
        self._start(w)

    def _on_temp(self, size) -> None:
        self._temp_scanning = False
        self._sync_refresh()
        self._temp_scanned_at = time.monotonic()
        if size is None:
            self._temp_bytes = None
            self.m_temp.set("—", "", "扫描失败")
            self._tiles["temp"].set_estimate("预计释放：未知")
            self._refresh_health()
            return
        self._temp_bytes = int(size)
        num, unit = _split(sys_stats.fmt_bytes(self._temp_bytes))
        color = "AMBER" if self._temp_bytes >= 500 * 1024 ** 2 else "TEXT"
        self.m_temp.set(num, unit, "可安全清理" if self._temp_bytes else "无需清理", color)
        self._tiles["temp"].set_estimate(
            f"预计释放约 {sys_stats.fmt_bytes(self._temp_bytes)}" if self._temp_bytes
            else "暂无可清理的临时文件")
        self._refresh_health()

    def _refresh_health(self) -> None:
        if self._mem_pct is None:
            self.ring.set_score(None, "TEXT_FAINT")
            return
        score, reasons = optimizer.health_score(
            self._mem_pct, self._disk_free_pct, self._temp_bytes,
            self._startup[0] if self._startup else None)
        if score >= 85:
            token, title = "GREEN", "系统状态良好"
        elif score >= 65:
            token, title = "AMBER", "建议进行优化"
        else:
            token, title = "RED", "需要优化"
        self.ring.set_score(score, token)
        self.hero_title.setText(title)
        self.hero_reason.set_full_text(
            " · ".join(reasons) if reasons else "内存、系统盘、临时文件与启动项均处于正常范围")

    # ------------------------------------------------------------ 电源计划
    def _load_plan(self) -> None:
        self._set_plan_busy(True, "正在读取…")
        w = TaskWorker(optimizer.active_power_plan)
        w.done.connect(self._apply_plan)
        w.failed.connect(lambda _m: self._apply_plan(("", "未知")))
        self._start(w)

    def _set_plan_busy(self, busy: bool, hint: str = "") -> None:
        self._plan_busy = busy
        self._sync_refresh()
        for t in self._plan_tiles.values():
            t.setEnabled(not busy)
        if hint:
            self.power_card.set_hint(hint)

    def _apply_plan(self, result) -> None:
        key, label = result
        self._plan_key = key
        self._set_plan_busy(False)
        for k, t in self._plan_tiles.items():
            t.set_current(k == key)
        if key:
            self.power_card.set_hint(f"当前：{label}")
            self._tiles["power"].set_estimate(
                "当前已是高性能" if key == "high" else f"当前为「{label}」· 切换后立即生效")
        else:
            short = label if len(label) <= 18 else label[:18] + "…"
            self.power_card.set_hint(f"当前：{short}（自定义方案）")
            self.power_card.hint_label.setToolTip(label)
            self._tiles["power"].set_estimate("当前为自定义方案 · 切换后立即生效")

    def _on_plan_clicked(self, key: str) -> None:
        if self._plan_busy or key == self._plan_key:
            return
        for k, t in self._plan_tiles.items():
            t.set_selected(k == key)
        self._set_plan_busy(True, "正在切换…")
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
    def _autostart_busy(self) -> bool:
        return getattr(self, "_auto_worker", None) is not None

    def _on_autostart(self, on: bool) -> None:
        self.auto_switch.setEnabled(False)
        w = TaskWorker(lambda: (optimizer.set_autostart(on), optimizer.autostart_enabled()))
        w.done.connect(lambda r, on=on: self._on_autostart_done(on, r))
        w.failed.connect(lambda _m, on=on: self._on_autostart_done(on, (False, not on)))
        self._auto_worker = w
        self._sync_refresh()
        self._start(w)

    def _on_autostart_done(self, on: bool, result) -> None:
        self._auto_worker = None
        self._sync_refresh()
        ok, actual = result
        self.auto_switch.blockSignals(True)
        self.auto_switch.setChecked(bool(actual))
        self.auto_switch.blockSignals(False)
        self.auto_switch.setEnabled(True)
        if ok and actual == on:
            self.cfg.autostart = on
            self.cfg.save()
            notify(self, "success", "开机自启", "已开启，下次登录时自动运行" if on else "已关闭")
        else:
            notify(self, "error", "开机自启", "写入启动项失败，请检查权限")

    # ------------------------------------------------------------ Windows 自动更新策略
    def _apply_policy(self, state, error: str | None = None) -> None:
        admin = getattr(self, "_is_admin", False)
        self._policy_state = state
        reason = ""
        if error or state is None:
            self.policy_icon.set_state("failed")
            self.policy_status.setText("无法读取更新策略")
            reason = error or "读取失败"
            self.policy_btn.setText("禁用自动更新")
            self.policy_btn.setEnabled(False)
        else:
            blocked, ours = state
            if blocked and ours:
                self.policy_icon.set_state("warning")
                self.policy_status.setText("自动更新已由 Nebula Monitor 禁用")
                self.policy_btn.setText("恢复原更新策略")
            elif blocked:
                self.policy_icon.set_state("warning")
                self.policy_status.setText("自动更新已被其他策略禁用")
                self.policy_btn.setText("恢复原更新策略")
                reason = "该策略由组织或其他工具设置，Nebula Monitor 不会改动它。"
            else:
                self.policy_icon.set_state("done")
                self.policy_status.setText("自动更新已开启（Windows 默认）")
                self.policy_btn.setText("禁用自动更新")
            can_change = not blocked or ours
            if can_change and not admin:
                reason = "需要以管理员身份运行 Nebula Monitor 才能更改此策略。"
            self.policy_btn.setEnabled(can_change and admin)
        self.policy_reason_text.setText(reason)
        self.policy_reason.setVisible(bool(reason))
        self.policy_btn.setToolTip(reason)

    def _toggle_windows_updates(self) -> None:
        state = getattr(self, "_policy_state", None)
        if self._policy_busy or not state:
            return
        blocked, ours = state
        if blocked and not ours:
            return
        if blocked:
            title = "恢复 Windows 自动更新？"
            text = ("将把更新策略还原为修改前的状态，并删除 Nebula Monitor 的备份记录。\n\n"
                    "恢复后 Windows 会重新按默认方式自动下载和安装更新。")
            yes = "恢复原策略"
        else:
            title = "禁用 Windows 自动更新？"
            text = (f"将写入本机组策略：\n{update_policy.POLICY_PATH} = 1\n\n"
                    "• Windows 将不再自动下载和安装更新，包括安全更新\n"
                    "• 仍可在「设置 › Windows 更新」中手动检查并安装\n"
                    "• 对本机所有用户生效，可能需要重启后完全生效\n\n"
                    "如何恢复：原值已备份，随时回到本页点击「恢复原更新策略」即可还原。")
            yes = "禁用自动更新"
        dialog = MessageBox(title, text, self.window())
        dialog.yesButton.setText(yes)
        dialog.cancelButton.setText("取消")
        if not dialog.exec():
            return
        self._policy_busy = True
        self._sync_refresh()
        self.policy_btn.setEnabled(False)
        self.policy_btn.setText("正在应用…")
        w = TaskWorker(update_policy.set_automatic_updates_blocked, not blocked)
        w.done.connect(lambda st, b=blocked: self._on_policy_set(b, st, None))
        w.failed.connect(lambda m, b=blocked: self._on_policy_set(b, None, m))
        self._start(w)

    def _on_policy_set(self, was_blocked: bool, state, error) -> None:
        self._policy_busy = False
        self._sync_refresh()
        if error:
            notify(self, "error", "无法更改 Windows 更新策略", error, duration=5000)
            self._run_probe()
            return
        self._apply_policy(state)
        if was_blocked:
            notify(self, "success", "已恢复原更新策略", "Windows 将重新自动下载和安装更新。")
            self._append_log("[更新策略] 已恢复原自动更新策略")
        else:
            notify(self, "success", "已禁用自动更新",
                   "可随时在本页恢复。策略可能在重启或刷新后完全生效。", duration=4000)
            self._append_log("[更新策略] 已禁用 Windows 自动更新（NoAutoUpdate = 1）")

    # ------------------------------------------------------------ 日志
    def _toggle_log(self) -> None:
        vis = not self.log.isVisible()
        self.log.setVisible(vis)
        self.log_toggle.setIcon(FIF.CHEVRON_DOWN_MED if vis else FIF.CHEVRON_RIGHT_MED)

    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)
        self._log_lines += 1
        self._update_log_head()

    def _clear_log(self) -> None:
        self.log.clear()
        self._log_lines = 0
        self._update_log_head()

    def _copy_log(self) -> None:
        if self._log_lines:
            QApplication.clipboard().setText(self.log.toPlainText())
            notify(self, "success", "已复制执行日志", f"共 {self._log_lines} 行")

    def _update_log_head(self) -> None:
        self.log_count.setText(f"{self._log_lines} 行" if self._log_lines else "暂无记录")
        self.log_copy.setEnabled(self._log_lines > 0)
        self.log_clear.setEnabled(self._log_lines > 0 and not self._running)

    # ------------------------------------------------------------ 一键优化
    def _toggle_task(self, tile: _TaskTile) -> None:
        if self._running:
            return
        tile.set_selected(not tile.is_selected())
        if tile._status != "idle":  # noqa: SLF001 — 重新选择时清掉上次的结果
            for t in self._tiles.values():
                t.set_state("idle")
        self._update_selection()

    def _update_selection(self) -> None:
        n = sum(1 for t in self._tiles.values() if t.is_selected())
        self.sel_label.setText(f"已选 {n} / {len(self._tiles)} 项")
        if not self._running:
            self.run_btn.setEnabled(n > 0)
            self.run_hint.setText(f"将执行 {n} 项优化" if n else "请先在下方选择优化项目")

    def _run(self) -> None:
        if self._running:
            return
        tasks = {k: t.is_selected() for k, t in self._tiles.items()}
        if not any(tasks.values()):
            notify(self, "warning", "提示", "请至少选择一项")
            return
        if tasks.get("temp"):
            confirm = MessageBox("确认清理临时文件？",
                                 "将永久删除用户和系统临时目录中超过 7 天的文件以及缩略图缓存。"
                                 "如需先查看文件明细，请前往清理页。", self.window())
            confirm.yesButton.setText("继续优化")
            confirm.cancelButton.setText("取消")
            accepted = confirm.exec()
            confirm.deleteLater()
            if not accepted:
                return
        self._running = True
        self._sync_refresh()
        self._t0 = time.monotonic()
        self._total_steps = sum(tasks.values())
        self._done_steps = 0
        for k, t in self._tiles.items():
            t.setEnabled(tasks[k])
            t.set_state("pending" if tasks[k] else "skipped")
        self.run_btn.setEnabled(False)
        self.run_btn.setText("正在优化…")
        self.run_hint.setText(f"0 / {self._total_steps} 项完成")
        self.state_pill.set_state("执行中", "blue")
        self.banner.hide()
        self.progress.setValue(0)
        self.progress.show()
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
            tile = self._tiles.get(key)
            if tile is not None:
                tile.set_state(state, detail)
            if state in ("done", "failed"):
                self._done_steps += 1
            total = max(self._total_steps, 1)
            running = 0.5 if state == "running" else 0.0
            self.progress.setValue(int((self._done_steps + running) * 100 / total))
            self.run_hint.setText(f"{self._done_steps} / {self._total_steps} 项完成")
            return
        self._append_log(msg)

    def _finish(self) -> None:
        self._running = False
        self._sync_refresh()
        for t in self._tiles.values():
            t.setEnabled(True)
        self.run_btn.setText("立即优化")
        self.progress.hide()
        self._update_selection()
        self._append_log("— 优化结束 —")

    def _on_done(self, result: dict) -> None:
        steps = result.get("steps", [])
        ok, total = result.get("ok", 0), result.get("total", len(steps))
        freed_b = int(result.get("freed_bytes", 0))
        freed = sys_stats.fmt_bytes(freed_b)
        secs = max(1, math.ceil(time.monotonic() - getattr(self, "_t0", time.monotonic())))
        all_ok = ok == total
        self.state_pill.set_state("已完成" if all_ok else "部分失败",
                                  "green" if all_ok else "amber")
        self.banner.set("done" if all_ok else "partial",
                        "优化完成" if all_ok else "部分项目未成功",
                        f"{ok} / {total} 项成功 · 共释放 {freed} · 用时 {secs} 秒")
        self.banner.show()
        notify(self, "success" if all_ok else "warning", "优化完成",
               f"{ok} / {total} 项成功，共释放 {freed}")
        self._last = {"time": time.time(), "ok": ok, "total": total, "freed_bytes": freed_b}
        self._show_last()
        self._finish()
        if self._tiles["power"].is_selected():
            self._load_plan()
        if self._tiles["temp"].is_selected():
            self._scan_temp()

    def _on_failed(self, msg: str) -> None:
        for t in self._tiles.values():
            if t.icon.state in ("pending", "running"):
                t.set_state("failed", "未完成")
        self.state_pill.set_state("失败", "red")
        self.banner.set("failed", "优化失败", msg)
        self.banner.show()
        self._append_log(f"优化失败：{msg}")
        notify(self, "error", "优化失败", msg)
        self._finish()
