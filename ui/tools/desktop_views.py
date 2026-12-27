"""桌面与系统类工具的详细视图：屏幕取色、保持唤醒、计时提醒、音频输出、窗口置顶。"""
from __future__ import annotations

import ctypes
import colorsys
import re
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QTimer, QRectF, QEvent, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QSizePolicy, QStackedWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, StrongBodyLabel, LineEdit, SpinBox, SwitchButton, PushButton,
    PrimaryPushButton, TransparentPushButton, MessageBox, FluentIcon as FIF,
    IndicatorPosition, isDarkTheme, qconfig, SimpleCardWidget, IconWidget,
)

from ui import theme
from ui.common import Card, StatusPill, hline, notify
from ui.widgets.components import ElidedStrongLabel, ElidedCaptionLabel, num_font
from ui.tools.base import (
    ToolView, TwoPane, CountdownRing, ChipGroup, StatePanel, CopyRow, caption, copy_text,
    tip, mono_font,
)
from ui.tools.services import fmt_clock


def switch(checked=False) -> SwitchButton:
    sw = SwitchButton("关", None, IndicatorPosition.RIGHT)
    sw.setOnText("开")
    sw.setOffText("关")
    sw.setChecked(checked)
    return sw


def row(label: str, widget: QWidget) -> QHBoxLayout:
    r = QHBoxLayout()
    r.setSpacing(10)
    r.addWidget(BodyLabel(label))
    r.addStretch(1)
    r.addWidget(widget)
    return r


def minutes_spin(value: int) -> SpinBox:
    s = SpinBox()
    s.setRange(1, 1440)
    s.setValue(value)
    s.setSuffix(" 分钟")
    s.setFixedWidth(150)
    return s


# ================================================================ 屏幕取色
class Swatch(QWidget):
    """圆角色块；可点击（最近颜色）。"""

    clicked = Signal(str)

    def __init__(self, color: str = "", size: int | None = None, radius: int = 10, parent=None):
        super().__init__(parent)
        self._color = color
        self._radius = radius
        self._hover = False
        if size:
            self.setFixedSize(size, size)
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.StrongFocus)
        qconfig.themeChanged.connect(self.update)

    def set_color(self, color: str) -> None:
        self._color = color
        self.setToolTip(color)
        self.setAccessibleName(f"复制颜色 {color}" if color else "")
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def keyPressEvent(self, event):
        if self._color and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit(self._color)
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._color and self.rect().contains(e.pos()):
            self.clicked.emit(self._color)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self._color:
            p.setBrush(QColor(self._color))
            active = self._hover or self.hasFocus()
            p.setPen(QPen(QColor(theme.accent()) if active else QColor(theme.BORDER_STRONG),
                          2 if active else 1))
        else:
            p.setBrush(QColor(theme.CARD_ALT))
            pen = QPen(QColor(theme.BORDER_STRONG), 1.2)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
        p.drawRoundedRect(r, self._radius, self._radius)
        if self._color and self.height() > 60:
            c = QColor(self._color)
            light = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 150
            p.setPen(QColor(0, 0, 0, 200) if light else QColor(255, 255, 255, 230))
            p.setFont(mono_font(20, QFont.Weight.DemiBold))
            p.drawText(r.adjusted(16, 0, -16, -12), Qt.AlignLeft | Qt.AlignBottom, self._color)
        if not self._color and self.height() > 60:
            p.setPen(QColor(theme.TEXT_FAINT))
            p.drawText(r, Qt.AlignCenter, "尚未取色")
        p.end()


def parse_color(text: str) -> QColor | None:
    t = text.strip()
    if not t:
        return None
    if re.fullmatch(r"#?[0-9a-fA-F]{6}|#?[0-9a-fA-F]{3}", t):
        c = QColor(t if t.startswith("#") else "#" + t)
        return c if c.isValid() else None
    if t.lower().startswith("rgb(") and t.endswith(")"):
        t = t[4:-1].strip()
    parts = t.split(",") if "," in t else t.split()
    if len(parts) == 3 and all(re.fullmatch(r"[0-9]{1,3}", n.strip()) and int(n) <= 255 for n in parts):
        return QColor(*map(int, parts))
    return None


class ColorView(ToolView):
    MAX_RECENT = 16

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.picker = None
        self._hidden_window = False
        from core.config import get_settings
        self.recent = list(get_settings().recent_colors)[: self.MAX_RECENT]

        side = Card("取色", icon=FIF.PALETTE, spacing=12)
        self.swatch = Swatch(radius=12)
        self.swatch.setMinimumHeight(150)
        self.swatch.clicked.connect(lambda value: copy_text(self, value, "HEX"))
        self.swatch.setCursor(Qt.PointingHandCursor)
        self.swatch.setFocusPolicy(Qt.StrongFocus)
        side.body.addWidget(self.swatch)
        self.pick_btn = PrimaryPushButton(FIF.EDIT, "开始取色")
        self.pick_btn.setMinimumHeight(34)
        self.pick_btn.clicked.connect(self.pick)
        side.body.addWidget(self.pick_btn)
        self.hide_sw = switch(True)
        side.body.addLayout(row("取色时隐藏本窗口", self.hide_sw))
        side.body.addWidget(caption("在鼠标所在屏幕上点击即可取色，Esc 或右键取消；取色后自动复制 HEX"))
        side.body.addWidget(hline())
        side.body.addWidget(BodyLabel("手动输入"))
        self.input = LineEdit()
        self.input.setPlaceholderText("#2563EB 或 37, 99, 235")
        self.input.setClearButtonEnabled(True)
        self.input.returnPressed.connect(self._from_input)
        self.input.textChanged.connect(self._input_changed)
        side.body.addWidget(self.input)

        main = Card("颜色值", icon=FIF.CODE, spacing=12)
        self.rows = {k: CopyRow(k, f"{k} 颜色值") for k in ("HEX", "RGB", "HSL", "CSS", "HSV")}
        for r in self.rows.values():
            main.body.addWidget(r)
        main.body.addWidget(hline())
        head = QHBoxLayout()
        head.addWidget(StrongBodyLabel("最近颜色"))
        self.recent_hint = caption("点击色块查看并复制", wrap=False)
        head.addWidget(self.recent_hint)
        head.addStretch(1)
        self.clear_btn = TransparentPushButton(FIF.DELETE, "清空")
        self.clear_btn.clicked.connect(self._clear_recent)
        head.addWidget(self.clear_btn)
        main.body.addLayout(head)
        from qfluentwidgets import FlowLayout
        self.palette_box = QWidget()
        self.palette = FlowLayout(self.palette_box)
        self.palette.setContentsMargins(0, 0, 0, 0)
        self.palette.setHorizontalSpacing(8)
        self.palette.setVerticalSpacing(8)
        self.swatches = []
        for _ in range(self.MAX_RECENT):
            s = Swatch(size=34, radius=8)
            s.clicked.connect(lambda c: self.set_color(QColor(c), remember=False, copy=True))
            self.palette.addWidget(s)
            self.swatches.append(s)
        main.body.addWidget(self.palette_box)
        self.recent_empty = caption("取色后会保存在这里（最多 16 个）")
        main.body.addWidget(self.recent_empty)
        main.body.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=340))
        self._render_recent()
        if self.recent:
            self.set_color(QColor(self.recent[0]), remember=False)
        else:
            for r in self.rows.values():
                r.set_value("")

    def set_color(self, c: QColor, remember: bool = True, copy: bool = False) -> None:
        if not c.isValid():
            return
        hex_value = c.name().upper()
        h, l, s = colorsys.rgb_to_hls(c.redF(), c.greenF(), c.blueF())
        self.swatch.set_color(hex_value)
        self.swatch.setToolTip(f"{hex_value} · 点击复制 HEX")
        self.rows["HEX"].set_value(hex_value)
        self.rows["RGB"].set_value(f"{c.red()}, {c.green()}, {c.blue()}")
        self.rows["HSL"].set_value(f"{round(h * 360)}°, {round(s * 100)}%, {round(l * 100)}%")
        self.rows["HSV"].set_value(f"{max(0, c.hsvHue())}°, {c.hsvSaturationF():.0%}, {c.valueF():.0%}")
        self.rows["CSS"].set_value(f"rgb({c.red()} {c.green()} {c.blue()})")
        if remember:
            self.recent = [hex_value, *[x for x in self.recent if x != hex_value]][: self.MAX_RECENT]
            self._save_recent()
            self._render_recent()
        if copy:
            copy_text(self, hex_value, f"颜色 {hex_value}")

    def _render_recent(self) -> None:
        for i, s in enumerate(self.swatches):
            s.set_color(self.recent[i] if i < len(self.recent) else "")
            s.setVisible(i < len(self.recent))
        has = bool(self.recent)
        self.palette_box.setVisible(has)
        self.recent_empty.setVisible(not has)
        self.clear_btn.setVisible(has)
        self.recent_hint.setVisible(has)

    def _save_recent(self) -> None:
        from core.config import get_settings
        cfg = get_settings()
        cfg.recent_colors = list(self.recent[:self.MAX_RECENT])
        cfg.save()

    def _clear_recent(self) -> None:
        self.recent = []
        self._save_recent()
        self._render_recent()

    def _input_changed(self, text) -> None:
        c = parse_color(text)
        if hasattr(self.input, "setError"):
            self.input.setError(bool(text.strip()) and c is None)
        if c is not None:
            self.set_color(c, remember=False)

    def _from_input(self) -> None:
        c = parse_color(self.input.text())
        if c is None:
            notify(self, "warning", "无法识别的颜色", "支持 #RRGGBB、#RGB 或 R, G, B")
            return
        self.set_color(c)

    # ---- 取色流程
    def pick(self) -> None:
        win = self.window()
        if self.hide_sw.isChecked() and win is not None and win.isVisible():
            self._hidden_window = True
            win.hide()
            QTimer.singleShot(220, self._open_picker)
        else:
            self._open_picker()

    def _open_picker(self) -> None:
        from ui.desktop_tools import ColorPicker
        self.picker = ColorPicker()
        self.picker.picked.connect(self._picked)
        self.picker.installEventFilter(self)
        self.picker.show()
        self.picker.activateWindow()
        self.picker.raise_()

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if obj is self.picker and e.type() == QEvent.Close:
            QTimer.singleShot(0, self._restore)
        return False

    def _picked(self, hex_value: str, _rgb: str) -> None:
        self.set_color(QColor(hex_value), copy=False)
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(hex_value)
        QTimer.singleShot(60, lambda: notify(self, "success", f"已取色 {hex_value}", "HEX 已复制到剪贴板", 1800))

    def _restore(self) -> None:
        if self.picker is not None:
            self.picker.deleteLater()
            self.picker = None
        if self._hidden_window:
            self._hidden_window = False
            win = self.window()
            win.show()
            win.raise_()
            win.activateWindow()

    @property
    def picking(self) -> bool:
        return self.picker is not None

    def shutdown(self) -> None:
        if self.picker is not None:
            self.picker.close()


# ================================================================ 保持唤醒
class AwakeView(ToolView):
    PRESETS = [("15 分钟", 15), ("30 分钟", 30), ("1 小时", 60), ("2 小时", 120), ("4 小时", 240),
               ("直到手动停止", 0), ("自定义", -1)]

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.svc = hub.awake
        side = Card("时长", icon=FIF.STOP_WATCH, spacing=12)
        self.chips = ChipGroup(self.PRESETS)
        self.chips.selected.connect(self._preset)
        side.body.addWidget(self.chips)
        self.custom = minutes_spin(45)
        self.custom_row = QWidget()
        cr = QHBoxLayout(self.custom_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.addWidget(BodyLabel("自定义时长"))
        cr.addStretch(1)
        cr.addWidget(self.custom)
        side.body.addWidget(self.custom_row)
        side.body.addWidget(hline())
        self.screen_sw = switch(False)
        side.body.addLayout(row("同时保持屏幕点亮", self.screen_sw))
        side.body.addWidget(caption("关闭时只阻止系统睡眠，显示器仍可按电源计划熄屏。"
                                    "仅在 Nebula Monitor 运行期间生效，到期、停止或退出后自动恢复。"))
        self.chips.set_value(30)
        self.custom_row.hide()

        main = Card("状态", icon=FIF.POWER_BUTTON)
        center = QVBoxLayout()
        center.setSpacing(14)
        center.setContentsMargins(0, 8, 0, 8)
        self.ring = CountdownRing("AMBER", 204)
        center.addWidget(self.ring, 0, Qt.AlignHCenter)
        self.detail = BodyLabel("")
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setAlignment(Qt.AlignCenter)
        self.detail.setWordWrap(True)
        center.addWidget(self.detail)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.start_btn = PrimaryPushButton(FIF.PLAY, "开始保持唤醒")
        self.start_btn.setMinimumSize(160, 34)
        self.start_btn.clicked.connect(self.toggle)
        btns.addWidget(self.start_btn)
        self.extend_btn = PushButton(FIF.ADD, "延长 30 分钟")
        self.extend_btn.clicked.connect(self.extend)
        btns.addWidget(self.extend_btn)
        btns.addStretch(1)
        center.addLayout(btns)
        main.body.addLayout(center)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=340))
        self.svc.changed.connect(self._sync_visible)
        self.chips.selected.connect(self._update_preview)
        self.custom.valueChanged.connect(self._update_preview)
        self.sync()

    def _update_preview(self, *_):
        if not self.svc.active:
            seconds = self._seconds()
            self.ring.set_state(0, fmt_clock(seconds) if seconds else "∞", "未启用", active=False)

    def _preset(self, minutes) -> None:
        self.custom_row.setVisible(minutes == -1)

    def _seconds(self) -> int:
        v = self.chips.value()
        if v == -1:
            return self.custom.value() * 60
        return int(v or 0) * 60

    def toggle(self) -> None:
        if self.svc.active:
            self.svc.stop()
            notify(self, "info", "已停止保持唤醒", "系统将按电源计划休眠")
            return
        try:
            self.svc.start(self._seconds(), self.screen_sw.isChecked())
        except Exception as exc:  # noqa: BLE001
            notify(self, "error", "无法保持唤醒", str(exc))

    def extend(self) -> None:
        if self.svc.active and self.svc.total:
            try:
                self.svc.start(self.svc.remaining() + 30 * 60, self.svc.display)
            except RuntimeError as exc:
                notify(self, "error", "延长失败", str(exc))

    def _sync_visible(self):
        if self.isVisible():
            self.sync()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync()

    def sync(self) -> None:
        s = self.svc
        self.custom.setEnabled(not s.active)
        if not s.active:
            self._update_preview()
            self.detail.setText("选择时长后开始，电脑将不会自动睡眠")
            self.start_btn.setText("开始保持唤醒")
            self.start_btn.setIcon(FIF.PLAY)
            self.extend_btn.hide()
            self.chips.setEnabled(True)
            self.screen_sw.setEnabled(True)
            return
        self.chips.setEnabled(False)
        self.screen_sw.setEnabled(False)
        self.screen_sw.setChecked(s.display)
        if s.total:
            minutes = int(round(s.total / 60))
            self.chips.set_value(minutes if minutes in dict((v, 1) for _t, v in self.PRESETS) else -1)
            self.custom.setValue(max(1, min(1440, minutes)))
        else:
            self.chips.set_value(0)
        self.custom_row.setVisible(self.chips.value() == -1)
        self.start_btn.setText("停止")
        self.start_btn.setIcon(FIF.PAUSE)
        what = "系统与屏幕" if s.display else "系统"
        if s.total:
            left = s.remaining()
            self.ring.set_state(left / s.total, fmt_clock(left), "剩余时间")
            self.detail.setText(f"保持{what}唤醒至 {s.ends_at:%H:%M}" if s.ends_at else "")
            self.extend_btn.show()
        else:
            self.ring.set_state(1, "∞", "直到手动停止")
            self.detail.setText(f"正在保持{what}唤醒")
            self.extend_btn.hide()


# ================================================================ 计时提醒
class ReminderView(ToolView):
    PRESETS = [("5 分钟", 5), ("10 分钟", 10), ("25 分钟 · 番茄钟", 25), ("45 分钟", 45),
               ("1 小时", 60), ("自定义", -1)]

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.svc = hub.reminder
        side = Card("提醒设置", icon=FIF.RINGER, spacing=12)
        self.chips = ChipGroup(self.PRESETS)
        self.chips.selected.connect(lambda v: self.custom_row.setVisible(v == -1))
        side.body.addWidget(self.chips)
        self.custom = minutes_spin(20)
        self.custom_row = QWidget()
        cr = QHBoxLayout(self.custom_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.addWidget(BodyLabel("自定义时长"))
        cr.addStretch(1)
        cr.addWidget(self.custom)
        side.body.addWidget(self.custom_row)
        self.custom_row.hide()
        side.body.addWidget(BodyLabel("提醒内容"))
        self.text = LineEdit()
        self.text.setText("该休息一下了")
        self.text.setClearButtonEnabled(True)
        side.body.addWidget(self.text)
        side.body.addWidget(hline())
        self.repeat_sw = switch(False)
        side.body.addLayout(row("重复提醒", self.repeat_sw))
        side.body.addWidget(caption("开启后每到时长提醒一次，可用作休息提醒；通过托盘通知与应用内通知提示，"
                                    "程序退出后不再计时。"))
        self.chips.set_value(25)

        main = Card("倒计时", icon=FIF.STOP_WATCH)
        center = QVBoxLayout()
        center.setSpacing(14)
        center.setContentsMargins(0, 8, 0, 8)
        self.ring = CountdownRing("CHART_GPU", 204)
        center.addWidget(self.ring, 0, Qt.AlignHCenter)
        self.detail = BodyLabel("")
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setAlignment(Qt.AlignCenter)
        self.detail.setWordWrap(True)
        center.addWidget(self.detail)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.start_btn = PrimaryPushButton(FIF.PLAY, "开始计时")
        self.start_btn.setMinimumSize(140, 34)
        self.start_btn.clicked.connect(self.start_or_pause)
        btns.addWidget(self.start_btn)
        self.stop_btn = PushButton(FIF.CLOSE, "停止")
        self.stop_btn.clicked.connect(self.svc.stop)
        btns.addWidget(self.stop_btn)
        btns.addStretch(1)
        center.addLayout(btns)
        main.body.addLayout(center)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=340))
        self.svc.changed.connect(self._sync_visible)
        self.chips.selected.connect(self._update_preview)
        self.custom.valueChanged.connect(self._update_preview)
        self.sync()

    def _update_preview(self, *_):
        if not self.svc.active:
            self.ring.set_state(0, fmt_clock(self._seconds()), "未开始", active=False)

    def _seconds(self) -> int:
        v = self.chips.value()
        return (self.custom.value() if v == -1 else int(v or 25)) * 60

    def start_or_pause(self) -> None:
        s = self.svc
        if s.paused:
            s.resume()
        elif s.active:
            s.pause()
        else:
            s.start(self._seconds(), self.text.text().strip() or "倒计时结束", self.repeat_sw.isChecked())

    def _sync_visible(self):
        if self.isVisible():
            self.sync()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync()

    def sync(self) -> None:
        s = self.svc
        editing = not s.active
        for w in (self.chips, self.custom, self.text, self.repeat_sw):
            w.setEnabled(editing)
        self.stop_btn.setVisible(s.active)
        if s.active:
            minutes = int(round(s.total / 60))
            self.chips.set_value(minutes if minutes in dict((v, 1) for _t, v in self.PRESETS) else -1)
            self.custom.setValue(max(1, min(1440, minutes)))
            self.custom_row.setVisible(self.chips.value() == -1)
            self.text.setText(s.text)
            self.repeat_sw.setChecked(s.repeat)
        if not s.active:
            self.ring.set_state(0, fmt_clock(self._seconds()), "未开始", active=False)
            self.detail.setText(f"已提醒 {s.count} 次" if s.count else "选择时长后开始计时")
            self.start_btn.setText("开始计时")
            self.start_btn.setIcon(FIF.PLAY)
            return
        left = s.remaining()
        sub = "已暂停" if s.paused else ("下次提醒" if s.repeat else "剩余时间")
        self.ring.set_state(left / s.total if s.total else 0, fmt_clock(left), sub)
        ends = datetime.now() + timedelta(seconds=left)
        parts = [f"「{s.text}」"]
        if not s.paused:
            parts.append(f"{ends:%H:%M} 提醒")
        if s.repeat:
            parts.append(f"每 {int(s.total // 60)} 分钟重复")
        if s.count:
            parts.append(f"已提醒 {s.count} 次")
        self.detail.setText(" · ".join(parts))
        self.start_btn.setText("继续" if s.paused else "暂停")
        self.start_btn.setIcon(FIF.PLAY if s.paused else FIF.PAUSE)


# ================================================================ 音频输出
class DeviceCard(SimpleCardWidget):
    """音频设备卡片：当前默认设备以强调色描边 + 「当前默认」胶囊。"""

    def __init__(self, device: dict, on_switch, parent=None):
        super().__init__(parent)
        self.device = device
        self.current = bool(device.get("default"))
        self.setFixedHeight(68)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 14, 10)
        lay.setSpacing(14)
        name = device.get("name") or "未知设备"
        lower = name.lower()
        icon = FIF.HEADPHONE if any(k in lower for k in ("耳机", "headphone", "headset", "buds", "airpods")) else FIF.SPEAKERS
        ic = IconWidget(icon)
        ic.setFixedSize(22, 22)
        lay.addWidget(ic)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title = ElidedStrongLabel(name)
        texts.addWidget(self.title)
        sub = ElidedCaptionLabel("系统、媒体与通信均使用此设备" if self.current else "可用的播放设备")
        sub.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        texts.addWidget(sub)
        lay.addLayout(texts, 1)
        if self.current:
            lay.addWidget(StatusPill("当前默认", "blue"))
        else:
            self.btn = PushButton("设为默认")
            self.btn.clicked.connect(lambda: on_switch(device, self.btn))
            lay.addWidget(self.btn)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.current:
            accent = QColor(theme.accent())
            fill = QColor(accent)
            fill.setAlpha(26 if isDarkTheme() else 14)
            p.setBrush(QColor(theme.CARD))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(r, 8, 8)
            p.setBrush(fill)
            p.setPen(QPen(accent, 1.4))
        else:
            p.setBrush(QColor(theme.CARD))
            p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawRoundedRect(r, 8, 8)
        p.end()


class AudioView(ToolView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.devices: list[dict] = []
        card = Card("播放设备", icon=FIF.SPEAKERS)
        self.pill = StatusPill("加载中", "gray")
        card.head.insertWidget(card.head.indexOf(card.hint_label) + 1, self.pill)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.load)
        card.head_right.addWidget(self.refresh_btn)
        self.stack = QStackedWidget()
        self.state = StatePanel(min_height=240)
        self.stack.addWidget(self.state)
        self.list_box = QWidget()
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(8)
        self.stack.addWidget(self.list_box)
        card.body.addWidget(self.stack)
        card.body.addWidget(caption("切换会同时更改「系统声音、媒体、通信」三个角色的默认播放设备；"
                                    "正在播放的程序可能需要重新开始播放。"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(card)

    def on_enter(self) -> None:
        self.load()

    def load(self) -> None:
        if self.busy():
            return
        from core import windows_tools
        if not getattr(self, "devices", None):
            self.stack.setCurrentIndex(0)
            self.state.show_state(None, "正在读取音频设备…", loading=True)
        self.list_box.setEnabled(False)
        self.pill.set_state("加载中", "gray")

        def failed(msg):
            self.stack.setCurrentIndex(0)
            self.pill.set_state("读取失败", "red")
            self.state.show_state(FIF.INFO, "无法读取音频设备", msg, "重试", self.load)
        self.run(windows_tools.audio_devices, self.show_devices, self.refresh_btn, on_error=failed)

    def show_devices(self, devices) -> None:
        self.list_box.setEnabled(True)
        updated = sorted(devices, key=lambda d: (not d.get("default"), (d.get("name") or "").casefold()))
        if updated and updated == getattr(self, "devices", None):
            self.pill.set_state(f"{len(updated)} 个设备", "blue")
            self.stack.setCurrentIndex(1)
            return
        self.devices = updated
        while self.list_lay.count():
            w = self.list_lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        if not self.devices:
            self.pill.set_state("无设备", "gray")
            self.stack.setCurrentIndex(0)
            self.state.show_state(FIF.MUTE, "没有可用的播放设备", "请连接扬声器或耳机后点击刷新", "刷新", self.load)
            return
        for d in self.devices:
            self.list_lay.addWidget(DeviceCard(d, self.confirm_switch))
        self.list_lay.addStretch(1)
        self.pill.set_state(f"{len(self.devices)} 个设备", "blue")
        self.stack.setCurrentIndex(1)

    def confirm_switch(self, device: dict, button) -> None:
        if self._tasks:
            return
        name = device.get("name") or "该设备"
        box = MessageBox("切换默认播放设备？", f"将把默认播放设备切换为「{name}」。", self.window())
        box.yesButton.setText("切换")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        from core import windows_tools

        self.refresh_btn.setEnabled(False)
        self.list_box.setEnabled(False)

        def finished():
            self.list_box.setEnabled(True)
            self.refresh_btn.setEnabled(True)
            self.load()

        self.run(lambda: windows_tools.set_audio(device["id"]),
                 lambda _: notify(self, "success", "已切换播放设备", name),
                 button, "切换中…", on_finished=finished)


# ================================================================ 窗口置顶
def window_title(hwnd: int) -> str:
    user = ctypes.windll.user32
    n = user.GetWindowTextLengthW(ctypes.c_void_p(hwnd))
    buf = ctypes.create_unicode_buffer(n + 1)
    user.GetWindowTextW(ctypes.c_void_p(hwnd), buf, n + 1)
    return buf.value


class KeyCap(QWidget):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self._text = text
        self._font = num_font(15, QFont.Weight.DemiBold)
        from PySide6.QtGui import QFontMetrics
        self.setFixedSize(max(44, QFontMetrics(self._font).horizontalAdvance(text) + 26), 40)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -3)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.BORDER_STRONG))
        p.drawRoundedRect(r.translated(0, 2), 7, 7)
        p.setBrush(QColor(theme.CARD_ALT))
        p.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
        p.drawRoundedRect(r, 7, 7)
        p.setFont(self._font)
        p.setPen(QColor(theme.TEXT))
        p.drawText(r, Qt.AlignCenter, self._text)
        p.end()


class RowFrame(QWidget):
    """列表行底板：浅一级的底色 + 细边框，随主题换色。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(theme.CARD_ALT))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.end()


class TopmostView(ToolView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        side = Card("全局快捷键", icon=FIF.PIN, spacing=12)
        keys = QHBoxLayout()
        keys.setSpacing(6)
        for i, k in enumerate(("Ctrl", "Alt", "T")):
            if i:
                plus = CaptionLabel("+")
                keys.addWidget(plus)
            keys.addWidget(KeyCap(k))
        keys.addStretch(1)
        side.body.addLayout(keys)
        self.enable_sw = switch(False)
        self.enable_sw.checkedChanged.connect(self._toggle)
        side.body.addLayout(row("启用快捷键", self.enable_sw))
        side.body.addWidget(hline())
        steps = ["1. 打开上面的开关", "2. 切换到想要置顶的窗口", "3. 按下 Ctrl + Alt + T 置顶；再按一次取消"]
        for s in steps:
            side.body.addWidget(BodyLabel(s))
        side.body.addWidget(caption("关闭快捷键或退出 Nebula Monitor 时，会自动取消由本程序置顶的所有窗口。"))

        main = Card("已置顶的窗口", icon=FIF.TILES)
        self.pill = StatusPill("0 个", "gray")
        main.head.insertWidget(main.head.indexOf(main.hint_label) + 1, self.pill)
        self.clear_btn = PushButton(FIF.UNPIN, "全部取消置顶")
        self.clear_btn.clicked.connect(self.unpin_all)
        main.head_right.addWidget(self.clear_btn)
        self.stack = QStackedWidget()
        self.state = StatePanel(min_height=240)
        self.stack.addWidget(self.state)
        self.list_box = QWidget()
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(8)
        self.stack.addWidget(self.list_box)
        main.body.addWidget(self.stack)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=340))
        hub.topmost_changed.connect(self.sync)
        self.sync()

    def on_enter(self):
        self.sync()

    def _toggle(self, on: bool) -> None:
        try:
            self.hub.set_topmost_enabled(on)
        except Exception as exc:  # noqa: BLE001
            self.enable_sw.blockSignals(True)
            self.enable_sw.setChecked(False)
            self.enable_sw.blockSignals(False)
            notify(self, "error", "无法启用快捷键", str(exc))
        self.sync()

    def _targets(self) -> list[int]:
        hk = self.hub.hotkey
        if hk is None:
            return []
        user = ctypes.windll.user32
        alive = [h for h in list(hk.targets) if user.IsWindow(ctypes.c_void_p(h))]
        hk.targets.intersection_update(alive)
        return alive

    def sync(self, *_):
        enabled = self.hub.hotkey is not None and self.hub.hotkey.enabled
        self.enable_sw.blockSignals(True)
        self.enable_sw.setChecked(enabled)
        self.enable_sw.blockSignals(False)
        targets = self._targets()
        while self.list_lay.count():
            w = self.list_lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.pill.set_state(f"{len(targets)} 个", "blue" if targets else "gray")
        self.clear_btn.setVisible(bool(targets))
        if not targets:
            self.stack.setCurrentIndex(0)
            if enabled:
                self.state.show_state(FIF.PIN, "还没有置顶的窗口", "切换到目标窗口后按 Ctrl + Alt + T")
            else:
                self.state.show_state(FIF.PIN, "快捷键未启用", "打开左侧开关后，即可用 Ctrl + Alt + T 置顶任意窗口")
            return
        for hwnd in targets:
            self.list_lay.addWidget(self._row(hwnd))
        self.list_lay.addStretch(1)
        self.stack.setCurrentIndex(1)

    def _row(self, hwnd: int) -> QWidget:
        card = RowFrame()
        card.setFixedHeight(52)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 8, 12, 8)
        ic = IconWidget(FIF.PIN)
        ic.setFixedSize(18, 18)
        lay.addWidget(ic)
        title = ElidedStrongLabel(window_title(hwnd) or f"窗口 0x{hwnd:X}")
        title.setToolTip(title.fullText())
        lay.addWidget(title, 1)
        btn = TransparentPushButton(FIF.UNPIN, "取消置顶")
        btn.clicked.connect(lambda: self.unpin(hwnd))
        lay.addWidget(btn)
        return card

    def unpin(self, hwnd: int) -> None:
        self.hub.unpin_window(hwnd)
        self.sync()

    def unpin_all(self) -> None:
        for hwnd in self._targets():
            self.hub.unpin_window(hwnd)
        self.sync()
