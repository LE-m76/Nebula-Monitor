"""设置页：Fluent 设置卡片（外观 / 监控 / 告警 / 启动与托盘 / 清理 / 关于）。

配置是 dataclass（``core.config.Settings``）而不是 qconfig，所以这里用自定义
``SettingCard`` 子类承载 SwitchButton / ComboBox / Slider：任何改动立即写回
``get_settings()``，并经过 300ms 防抖后保存到磁盘、调用 ``on_changed`` 让主窗口
应用（主题、强调色、云母、透明度、刷新间隔、托盘……）。
"""
from __future__ import annotations

import os
from typing import Callable

from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, QSize, QEvent, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QWidget
from qfluentwidgets import (
    SettingCard, SettingCardGroup, ExpandGroupSettingCard, SwitchButton,
    IndicatorPosition, ComboBox, Slider, PushButton, HyperlinkButton,
    TransparentToolButton, ColorDialog, MessageBox, FluentIcon as FIF,
    SearchLineEdit, isDarkTheme, qconfig, setFont,
)

from ui import theme
from ui.common import BasePage, notify
from core import config, optimizer
from core.updates import VERSION as APP_VERSION
from core.config import get_settings, reset_settings

GITHUB_URL = "https://github.com/LE-m76/Nebula-Monitor"


# ================================================================ 格式化
def fmt_seconds(ms: int) -> str:
    """1500 → "1.5 秒"，统一“数字 + 空格 + 单位”。"""
    return f"{ms / 1000:g} 秒"


def fmt_span(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} 秒"
    m, s = divmod(seconds, 60)
    return f"{m} 分钟" if s == 0 else f"{m} 分 {s} 秒"


# ================================================================ 卡片基类
class _Card(SettingCard):
    """在 ``SettingCard`` 基础上：右侧控件统一管理 + 描述文字过长时以 … 省略。"""

    def __init__(self, icon, title: str, content: str = "", parent=None):
        super().__init__(icon, title, content or None, parent)
        self._content = content
        self._right: list[QWidget] = []
        # 允许文字被压缩（由 _elide 负责省略），避免长描述撑宽整页
        self.titleLabel.setMinimumWidth(1)
        self.contentLabel.setMinimumWidth(1)
        self.contentLabel.setTextInteractionFlags(Qt.NoTextInteraction)

    def add_right(self, widget: QWidget, spacing: int = 16) -> QWidget:
        if self._right:
            self.hBoxLayout.insertSpacing(self.hBoxLayout.count() - 1, 8)
            self.hBoxLayout.insertWidget(self.hBoxLayout.count() - 1, widget, 0,
                                         Qt.AlignRight | Qt.AlignVCenter)
        else:
            self.hBoxLayout.addWidget(widget, 0, Qt.AlignRight | Qt.AlignVCenter)
            self.hBoxLayout.addSpacing(spacing)
        self._right.append(widget)
        return widget

    def setContent(self, content: str) -> None:  # noqa: N802
        self._content = content
        super().setContent(content)
        self.setFixedHeight(70 if content else 50)
        self._elide()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        right = sum(w.sizeHint().width() for w in self._right if not w.isHidden())
        right += 8 * max(0, len(self._right) - 1)
        # 16 左边距 + 16 图标 + 16 间距 + 24 与右侧控件的最小间隔 + 16 右边距
        avail = self.width() - right - 16 - 16 - 16 - 24 - 16
        avail = max(avail, 40)
        for lab, full in ((self.titleLabel, self.titleLabel.property("full") or self.titleLabel.text()),
                          (self.contentLabel, self._content)):
            if not full:
                continue
            lab.setProperty("full", full)
            shown = lab.fontMetrics().elidedText(full, Qt.ElideMiddle, avail)
            if shown != lab.text():
                lab.setText(shown)
            lab.setToolTip(full if shown != full else "")


class SwitchCard(_Card):
    toggled = Signal(bool)

    def __init__(self, icon, title: str, content: str = "", parent=None):
        super().__init__(icon, title, content, parent)
        self.switch = SwitchButton("关", self, IndicatorPosition.RIGHT)
        self.switch.setOnText("开")
        self.switch.setOffText("关")
        self.switch.checkedChanged.connect(self.toggled)
        self.add_right(self.switch)

    def isChecked(self) -> bool:  # noqa: N802
        return self.switch.isChecked()

    def setChecked(self, on: bool) -> None:  # noqa: N802
        self.switch.blockSignals(True)
        self.switch.setChecked(bool(on))
        self.switch.blockSignals(False)


class ComboCard(_Card):
    changed = Signal(object)

    def __init__(self, icon, title: str, content: str, items: list[tuple[str, object]],
                 parent=None, width: int = 168):
        super().__init__(icon, title, content, parent)
        self.combo = ComboBox(self)
        self.combo.setMinimumWidth(width)
        for text, data in items:
            self.combo.addItem(text, userData=data)
        self.combo.currentIndexChanged.connect(
            lambda i: self.changed.emit(self.combo.itemData(i)))
        self.add_right(self.combo)

    def value(self):
        return self.combo.currentData()

    def setValue(self, data, fallback_text: str | None = None) -> None:  # noqa: N802
        self.combo.blockSignals(True)
        idx = self.combo.findData(data)
        if idx < 0 and fallback_text:
            self.combo.addItem(fallback_text, userData=data)
            idx = self.combo.count() - 1
        if idx >= 0:
            self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)


class SliderCard(_Card):
    """滑块 + 右侧数值读数（固定宽度、右对齐，数值变化不抖动）。"""

    changed = Signal(int)

    def __init__(self, icon, title: str, content: str, lo: int, hi: int,
                 fmt: Callable[[int], str], step: int = 1, parent=None):
        super().__init__(icon, title, content, parent)
        self._fmt = fmt
        self._step = step
        self.value_label = QLabel(self)
        self.value_label.setObjectName("valueLabel")
        self.value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        widest = max((fmt(v) for v in (lo, hi, (lo + hi) // 2)),
                     key=lambda t: self.value_label.fontMetrics().horizontalAdvance(t))
        self.value_label.setFixedWidth(
            self.value_label.fontMetrics().horizontalAdvance(widest) + 14)
        self.slider = Slider(Qt.Horizontal, self)
        self.slider.setRange(lo, hi)
        self.slider.setSingleStep(step)
        self.slider.setPageStep(step)
        self.slider.setFixedWidth(220)
        self.slider.valueChanged.connect(self._on_value)
        box = QWidget(self)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(self.value_label)
        lay.addWidget(self.slider)
        self.add_right(box)

    def _on_value(self, v: int) -> None:
        if self._step > 1:
            snapped = round(v / self._step) * self._step
            snapped = max(self.slider.minimum(), min(self.slider.maximum(), snapped))
            if snapped != v:
                self.slider.setValue(snapped)
                return
        self.value_label.setText(self._fmt(v))
        self.changed.emit(v)

    def value(self) -> int:
        return self.slider.value()

    def setValue(self, v: int) -> None:  # noqa: N802
        self.slider.blockSignals(True)
        self.slider.setValue(int(v))
        self.slider.blockSignals(False)
        self.value_label.setText(self._fmt(self.slider.value()))


class ButtonCard(_Card):
    def __init__(self, icon, title: str, content: str, button: QWidget, parent=None):
        super().__init__(icon, title, content, parent)
        self.button = button
        self.add_right(button)


# ================================================================ 强调色
class ColorSwatch(QAbstractButton):
    """圆形色块；选中时外圈描边。"""

    def __init__(self, color: str, name: str, parent=None):
        super().__init__(parent)
        self.color = color
        self.setCheckable(True)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{name}  {color.upper()}")
        qconfig.themeChanged.connect(self.update)

    def set_color(self, color: str, name: str) -> None:
        self.color = color
        self.setToolTip(f"{name}  {color.upper()}")
        self.update()

    def enterEvent(self, e) -> None:
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        if self.isChecked():
            p.setPen(QPen(QColor(self.color), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r)
            inner = r.adjusted(4, 4, -4, -4)
        else:
            inner = r.adjusted(3, 3, -3, -3) if not self.underMouse() else r.adjusted(2, 2, -2, -2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(inner)
        p.end()


class AccentCard(_Card):
    changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(FIF.PALETTE, "强调色", "", parent)
        box = QWidget(self)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.swatches: list[ColorSwatch] = []
        for color, name in theme.ACCENT_PRESETS:
            sw = ColorSwatch(color, name, box)
            sw.clicked.connect(lambda _=False, c=color: self._pick(c))
            lay.addWidget(sw)
            self.swatches.append(sw)
        self.custom_swatch = ColorSwatch("#888888", "自定义", box)
        self.custom_swatch.clicked.connect(lambda: self._pick(self.custom_swatch.color))
        lay.addWidget(self.custom_swatch)
        lay.addSpacing(6)
        self.custom_btn = TransparentToolButton(FIF.EDIT, box)
        self.custom_btn.setToolTip("自定义颜色…")
        self.custom_btn.clicked.connect(self._open_dialog)
        lay.addWidget(self.custom_btn)
        self.add_right(box)
        self._current = theme.DEFAULT_ACCENT

    @staticmethod
    def preset_name(color: str) -> str | None:
        for c, n in theme.ACCENT_PRESETS:
            if c.lower() == color.lower():
                return n
        return None

    def set_color(self, color: str) -> None:
        self._current = color
        name = self.preset_name(color)
        is_custom = name is None
        self.custom_swatch.setVisible(is_custom)
        if is_custom:
            self.custom_swatch.set_color(color, "自定义")
        for sw in self.swatches:
            sw.setChecked(sw.color.lower() == color.lower())
        self.custom_swatch.setChecked(is_custom)
        self.setContent(f"{name or '自定义'} · {color.upper()}")

    def _pick(self, color: str) -> None:
        self.set_color(color)
        self.changed.emit(color)

    def _open_dialog(self) -> None:
        dlg = ColorDialog(QColor(self._current), "自定义强调色", self.window())
        dlg.colorChanged.connect(lambda c: self._pick(c.name()))
        dlg.exec()


# ================================================================ 展开式多开关
class SwitchGroupCard(ExpandGroupSettingCard):
    """一张可展开卡片里放多个开关；标题行显示“已选择 n / m 项”。"""

    changed = Signal(str, bool)

    def __init__(self, icon, title: str, items: list[tuple[str, str, str, object]],
                 suffix: str = "", parent=None):
        super().__init__(icon, title, "已开启 0 / 0 项", parent)
        self.search_text = " ".join([title, *(f"{name} {hint}" for _, name, hint, _ in items)])
        self._suffix = suffix
        self.switches: dict[str, SwitchButton] = {}
        for key, label, hint, ic in items:
            sw = SwitchButton("关", None, IndicatorPosition.RIGHT)
            sw.setOnText("开")
            sw.setOffText("关")
            sw.checkedChanged.connect(lambda on, k=key: self._on(k, on))
            g = self.addGroup(ic, label, hint, sw)
            g.titleLabel.setMinimumWidth(1)
            g.contentLabel.setMinimumWidth(1)
            self.switches[key] = sw

    def _on(self, key: str, on: bool) -> None:
        self._update_summary()
        self.changed.emit(key, on)

    def set_values(self, values: dict[str, bool]) -> None:
        for key, sw in self.switches.items():
            sw.blockSignals(True)
            sw.setChecked(bool(values.get(key, False)))
            sw.blockSignals(False)
        self._update_summary()

    def _update_summary(self) -> None:
        n = sum(sw.isChecked() for sw in self.switches.values())
        text = f"已开启 {n} / {len(self.switches)} 项"
        if self._suffix:
            text += f" · {self._suffix}"
        self.card.setContent(text)


# ================================================================ 页面
MEM_ITEMS = [
    ("clean_working_set", "裁剪进程工作集", "安全：仅把进程内存换出到页面文件", FIF.APPLICATION),
    ("clean_standby_list", "清理待机列表", "释放文件缓存；需要管理员权限，失败时自动跳过", FIF.HISTORY),
    ("clean_modified_page", "刷新已修改页列表", "把待写回的页面写入磁盘后释放", FIF.SAVE),
    ("clean_combined_list", "清理合并内存列表", "部分 Windows 版本不支持", FIF.LAYOUT),
    ("clean_system_cache", "清理系统文件缓存", "缩减系统缓存工作集", FIF.SYNC),
]

DISK_ITEMS = [
    ("disk_user_temp", "用户临时文件", "本地 Temp 目录，保留最近 7 天", FIF.DOCUMENT),
    ("disk_windows_temp", "系统临时文件", "Windows\\Temp 目录，保留最近 7 天", FIF.FOLDER),
    ("disk_thumbnails", "缩略图缓存", "删除后资源管理器会自动重建", FIF.PHOTO),
    ("disk_browser_cache", "浏览器缓存", "Edge / Chrome / Brave / Firefox，保留最近 1 天", FIF.GLOBE),
    ("disk_windows_update", "Windows 更新缓存", "已下载的更新安装包，不影响已安装补丁", FIF.UPDATE),
    ("disk_delivery_optimization", "传递优化缓存", "Windows 更新的 P2P 分发缓存", FIF.CLOUD_DOWNLOAD),
    ("disk_crash_dumps", "崩溃转储与错误报告", "程序崩溃转储与 Windows 错误报告", FIF.FEEDBACK),
    ("disk_recycle_bin", "回收站", "清空后无法恢复，默认不勾选", FIF.DELETE),
]

REFRESH_OPTIONS = [500, 1000, 1500, 2000, 3000, 5000, 10000]
TRAY_DEPENDENT = ("minimize_to_tray", "close_to_tray", "tray_click_toggle",
                  "show_tray_notification")


class SettingsPage(BasePage):
    def __init__(self, parent=None):
        super().__init__("settingsPage", "设置",
                         "所有改动即时生效并自动保存", parent)
        self.on_changed: Callable[[], None] | None = None
        self._loading = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(300)
        self._save_timer.timeout.connect(self._commit)
        self._groups: list[SettingCardGroup] = []
        self.switch_cards: dict[str, SwitchCard] = {}

        self._build_appearance()
        self._build_monitor()
        self._build_alerts()
        self._build_startup()
        self._build_memory()
        self._build_disk()
        self._build_about()

        self.load_values()
        self.search = SearchLineEdit()
        self.search.setAccessibleName("搜索设置")
        self.search.setPlaceholderText("搜索设置  Ctrl+F")
        self.search.setMaximumWidth(280)
        self.search.setMinimumWidth(225)
        self.actions.addWidget(self.search)
        self._expanded_before_search = {}
        self.search.textChanged.connect(self._filter_settings)
        self.search.installEventFilter(self)
        self.search.returnPressed.connect(self._focus_match)
        QShortcut(QKeySequence.Find, self).activated.connect(self.focus_search)

    def _focus_match(self):
        card = getattr(self, "_first_match", None)
        if self.search.text().strip() and card:
            self.ensureWidgetVisible(card, 0, 12)
            for widget in card.findChildren(QWidget):
                if widget.isVisible() and widget.isEnabled() and widget.focusPolicy() & Qt.TabFocus:
                    widget.setFocus(Qt.TabFocusReason)
                    break

    def focus_search(self) -> None:
        self.verticalScrollBar().setValue(0)
        self.search.setFocus()
        self.search.selectAll()

    def _filter_settings(self, query: str) -> None:
        terms = query.casefold().split()
        if terms and not self._expanded_before_search:
            self._expanded_before_search = {c: c.isExpand for c in (self.mem_card, self.disk_card)}
        matched = 0
        self._first_match = None
        for group in self._groups:
            count = 0
            for card in group.findChildren(QWidget, options=Qt.FindDirectChildrenOnly):
                if isinstance(card, _Card):
                    title = card.titleLabel.property("full") or card.titleLabel.text()
                    controls = " ".join(b.text() for b in card._right if isinstance(b, QAbstractButton))
                    text = f"{title} {card._content} {controls}"
                elif isinstance(card, SwitchGroupCard):
                    text = card.search_text
                else:
                    continue
                index = f"{group.titleLabel.text()} {text}".casefold()
                show = all(term in index for term in terms)
                if show and self._first_match is None:
                    self._first_match = card
                card.setVisible(show)
                if show and isinstance(card, SwitchGroupCard):
                    card.setExpand(True if terms else self._expanded_before_search.get(card, card.isExpand))
                count += int(show)
            group.setVisible(count > 0)
            group.cardLayout.invalidate()
            group.adjustSize()
            matched += count
        if not terms:
            self._expanded_before_search.clear()
        hint = f"找到 {matched} 个设置项" if matched else "没有匹配的设置，请换个关键词"
        self.subtitle_label.setText(hint if terms else "所有改动即时生效并自动保存")
        self.verticalScrollBar().setValue(0)

    # ------------------------------------------------------------ 构建辅助
    def _group(self, title: str) -> SettingCardGroup:
        g = SettingCardGroup(title, self.view)
        setFont(g.titleLabel, 16, QFont.DemiBold)
        g.titleLabel.adjustSize()
        g.installEventFilter(self)
        self.vbox.addWidget(g)
        self._groups.append(g)
        return g

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if (obj is getattr(self, "search", None) and e.type() == QEvent.KeyPress
                and e.key() == Qt.Key_Escape and self.search.text()):
            self.search.clear()
            return True
        # 展开式卡片改变高度时 SettingCardGroup 会自行 resize，
        # 外层 QVBoxLayout 并不知情：在这里让它重新布局，避免与下一组重叠。
        if e.type() == QEvent.Resize and obj in getattr(self, "_groups", ()):
            if e.size().height() != e.oldSize().height():
                self.vbox.invalidate()
                self.view.updateGeometry()
        return super().eventFilter(obj, e)

    def _switch(self, group: SettingCardGroup, field: str, icon, title: str,
                content: str = "") -> SwitchCard:
        card = SwitchCard(icon, title, content, group)
        card.toggled.connect(lambda on, f=field: self._set(f, on))
        group.addSettingCard(card)
        self.switch_cards[field] = card
        return card

    # ------------------------------------------------------------ 外观
    def _build_appearance(self) -> None:
        g = self._group("外观")
        self.theme_card = ComboCard(
            FIF.BRUSH, "主题", "选择浅色、深色，或跟随 Windows 设置自动切换",
            [("跟随系统", "auto"), ("浅色", "light"), ("深色", "dark")], g)
        self.theme_card.changed.connect(lambda v: self._set("theme_mode", v))
        g.addSettingCard(self.theme_card)

        self._switch(g, "compact", FIF.TILES, "紧凑布局", "缩小页面边距和组间距，显示更多内容")

        self.accent_card = AccentCard(g)
        self.accent_card.changed.connect(lambda c: self._set("accent", c))
        g.addSettingCard(self.accent_card)

        self._switch(g, "mica_effect", FIF.TRANSPARENT, "云母效果",
                     "Windows 11 下让窗口背景透出桌面色调")

        self.opacity_card = SliderCard(
            FIF.ZOOM, "窗口不透明度", "数值越低窗口越透明", 85, 100,
            lambda v: f"{v}%", parent=g)
        self.opacity_card.changed.connect(self._on_opacity)
        g.addSettingCard(self.opacity_card)

        self._switch(g, "animations", FIF.SPEED_MEDIUM, "界面动画",
                     "关闭后仪表与图表直接跳变，CPU 占用更低")

    # ------------------------------------------------------------ 监控
    def _build_monitor(self) -> None:
        g = self._group("监控")
        self.refresh_card = ComboCard(
            FIF.SYNC, "刷新间隔", "采集与界面刷新的周期，越长越省电",
            [(fmt_seconds(ms), ms) for ms in REFRESH_OPTIONS], g)
        self.refresh_card.changed.connect(lambda v: self._set("refresh_ms", int(v)))
        g.addSettingCard(self.refresh_card)

        self.history_card = SliderCard(
            FIF.HISTORY, "历史点数", "", 20, 180, lambda v: f"{v} 点", step=10, parent=g)
        self.history_card.changed.connect(lambda v: self._set("history_points", v))
        g.addSettingCard(self.history_card)

        self._switch(g, "pause_when_hidden", FIF.PAUSE, "窗口隐藏时暂停页面刷新",
                     "托盘、资源告警与历史记录仍会在后台更新")
        customize = PushButton(FIF.EDIT, "自定义", g)
        customize.clicked.connect(lambda: self.window().edit_floating_layout())
        g.addSettingCard(ButtonCard(FIF.LAYOUT, "性能浮窗", "选择显示指标、排列顺序和布局", customize, g))
        self._switch(g, "capture_hotkey", FIF.CLIPPING_TOOL, "全局截图翻译快捷键",
                     "按 Ctrl+Alt+Q 框选，确认后使用翻译页选中的引擎。本机引擎可离线翻译")

    def _update_history_hint(self) -> None:
        s = get_settings()
        span = s.history_points * s.refresh_ms / 1000
        self.history_card.setContent(f"折线图保留的采样数，当前约覆盖最近 {fmt_span(span)}")

    # ------------------------------------------------------------ 告警
    def _build_alerts(self) -> None:
        g = self._group("告警")
        self._switch(g, "alert_enabled", FIF.RINGER, "启用告警",
                     "占用超过阈值时通过托盘通知提醒")
        self.alert_cards: dict[str, SliderCard] = {}
        for field, icon, title, content in (
            ("alert_cpu", FIF.SPEED_HIGH, "CPU 阈值", "CPU 占用高于该值时提醒"),
            ("alert_mem", FIF.TILES, "内存阈值", "内存占用高于该值时提醒"),
            ("alert_disk", FIF.FOLDER, "系统盘阈值", "系统盘已用空间高于该值时提醒"),
        ):
            card = SliderCard(icon, title, content, 50, 100, lambda v: f"{v}%", parent=g)
            card.changed.connect(lambda v, f=field: self._set(f, v))
            g.addSettingCard(card)
            self.alert_cards[field] = card

        for field,title,low,high in (("alert_duration","持续超标秒数",0,300),
                                     ("alert_cooldown","同类通知间隔秒数",30,3600)):
            card = SliderCard(FIF.HISTORY,title,"",low,high,lambda v:f"{v} 秒",parent=g)
            card.changed.connect(lambda v,f=field:self._set(f,v))
            g.addSettingCard(card)
            self.alert_cards[field] = card
        self._switch(g, "bluetooth_alerts", FIF.BLUETOOTH, "蓝牙设备低电量提醒",
                     "每 5 分钟检查已连接设备，电量降至阈值时通知")
        self.bt_threshold = SliderCard(FIF.LEAF, "蓝牙设备电量阈值", "", 5, 50,
                                       lambda v: f"{v}%", step=5, parent=g)
        self.bt_threshold.changed.connect(lambda v: self._set("bluetooth_threshold", v))
        g.addSettingCard(self.bt_threshold)

    # ------------------------------------------------------------ 启动与托盘
    def _build_startup(self) -> None:
        g = self._group("启动与托盘")
        self.autostart_card = SwitchCard(FIF.POWER_BUTTON, "开机自启",
                                         "登录 Windows 后自动运行（写入当前用户启动项）", g)
        self.autostart_card.toggled.connect(self._on_autostart)
        g.addSettingCard(self.autostart_card)
        self._switch(g, "start_minimized", FIF.MINIMIZE, "启动时最小化",
                     "启动后不弹出主窗口，直接驻留托盘")
        self._switch(g, "tray_show", FIF.PIN, "显示托盘图标",
                     "在任务栏通知区域显示 Nebula Monitor 图标")
        self._switch(g, "minimize_to_tray", FIF.BACK_TO_WINDOW, "最小化到托盘",
                     "最小化时隐藏任务栏按钮，仅保留托盘图标")
        self._switch(g, "close_to_tray", FIF.CLOSE, "关闭时到托盘",
                     "点击关闭按钮时隐藏到托盘而不是退出程序")
        self._switch(g, "tray_click_toggle", FIF.VIEW, "单击托盘切换",
                     "单击托盘图标显示或隐藏主窗口")
        self._switch(g, "show_tray_notification", FIF.MESSAGE, "托盘通知",
                     "隐藏到托盘、后台操作完成时弹出提示")

    # ------------------------------------------------------------ 内存清理
    def _build_memory(self) -> None:
        g = self._group("内存清理")
        self.mem_card = SwitchGroupCard(FIF.BROOM, "清理范围", MEM_ITEMS, parent=g)
        self.mem_card.changed.connect(self._set)
        g.addSettingCard(self.mem_card)
        self._switch(g, "auto_clean_memory", FIF.SPEED_HIGH, "自动清理",
                     "内存占用超过阈值时在后台静默释放")
        self.auto_threshold_card = SliderCard(
            FIF.TILES, "自动清理阈值", "内存占用高于该值时触发", 60, 99,
            lambda v: f"{v}%", parent=g)
        self.auto_threshold_card.changed.connect(
            lambda v: self._set("auto_clean_threshold", v))
        g.addSettingCard(self.auto_threshold_card)
        self._switch(g, "auto_clean_notify", FIF.MESSAGE, "清理后通知",
                     "自动清理完成后发送托盘通知")

    # ------------------------------------------------------------ 磁盘清理
    def _build_disk(self) -> None:
        g = self._group("磁盘清理")
        self.disk_card = SwitchGroupCard(FIF.DELETE, "默认勾选的清理项", DISK_ITEMS,
                                         suffix="用于「清理」页的初始勾选", parent=g)
        self.disk_card.changed.connect(self._set)
        g.addSettingCard(self.disk_card)

    # ------------------------------------------------------------ 关于
    def _build_about(self) -> None:
        g = self._group("关于")
        link = HyperlinkButton(GITHUB_URL, "GitHub 主页", g, FIF.GITHUB)
        g.addSettingCard(ButtonCard(
            FIF.INFO, "Nebula Monitor",
            f"版本 {APP_VERSION} · 轻量的 Windows 系统监控与优化工具", link, g))

        keys = PushButton(FIF.INFO, "查看快捷键", g)
        keys.clicked.connect(self._show_shortcuts)
        g.addSettingCard(ButtonCard(FIF.SEARCH, "键盘快捷键",
                                    "搜索、刷新、工具切换与截图翻译", keys, g))

        open_btn = PushButton(FIF.FOLDER, "打开配置目录", g)
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(os.path.dirname(config.CONFIG_PATH))))
        g.addSettingCard(ButtonCard(FIF.DOCUMENT, "配置文件",
                                    os.path.normpath(config.CONFIG_PATH), open_btn, g))

        update_btn = PushButton("检查更新",g)
        update_btn.clicked.connect(self.show_update_dialog)
        g.addSettingCard(ButtonCard(FIF.INFO,"版本更新","查看 GitHub 最新正式版本与更新说明",update_btn,g))

        reset_btn = PushButton(FIF.CANCEL, "恢复默认", g)
        reset_btn.clicked.connect(self._reset)
        g.addSettingCard(ButtonCard(FIF.SYNC, "恢复默认设置",
                                    "将全部选项还原为初始值（不改变开机自启状态）",
                                    reset_btn, g))

    def _show_shortcuts(self):
        box = MessageBox("常用快捷键", "Ctrl+K     搜索页面和工具\nCtrl+,      打开设置\n"
                         "F5            刷新当前监控或重新扫描\nCtrl+F      页内查找（支持搜索的页面）\n"
                         "Ctrl+Alt+Q     截图翻译\nCtrl+Enter     翻译输入的文字\n"
                         "Esc          返回工具列表或关闭搜索", self.window())
        box.cancelButton.hide()
        box.yesButton.setText("知道了")
        box.exec()
        box.deleteLater()

    def show_update_dialog(self):
        from ui.update_dialog import UpdateDialog
        dialog = UpdateDialog(self.window())
        dialog.exec()
        if dialog.install_started:
            self.window()._quit()
        dialog.deleteLater()

    # ------------------------------------------------------------ 读取
    def load_values(self) -> None:
        """从 get_settings() 重新同步全部控件（不触发保存）。"""
        self._loading = True
        try:
            s = get_settings()
            self.theme_card.setValue(s.theme_mode)
            self.accent_card.set_color(s.accent)
            self.opacity_card.setValue(s.window_opacity)
            self.refresh_card.setValue(s.refresh_ms, fmt_seconds(s.refresh_ms))
            self.history_card.setValue(s.history_points)
            for field, card in self.alert_cards.items():
                card.setValue(getattr(s, field))
            self.auto_threshold_card.setValue(s.auto_clean_threshold)
            self.bt_threshold.setValue(s.bluetooth_threshold)
            for field, card in self.switch_cards.items():
                card.setChecked(getattr(s, field))
            self.autostart_card.setChecked(optimizer.autostart_enabled())
            self.mem_card.set_values({k: getattr(s, k) for k, *_ in MEM_ITEMS})
            self.disk_card.set_values({k: getattr(s, k) for k, *_ in DISK_ITEMS})
            self._sync_dependents()
        finally:
            self._loading = False

    def _sync_dependents(self) -> None:
        s = get_settings()
        for card in self.alert_cards.values():
            card.setEnabled(s.alert_enabled)
        self.auto_threshold_card.setEnabled(s.auto_clean_memory)
        self.bt_threshold.setEnabled(s.bluetooth_alerts)
        self.switch_cards["auto_clean_notify"].setEnabled(s.auto_clean_memory)
        for f in TRAY_DEPENDENT:
            self.switch_cards[f].setEnabled(s.tray_show)
        self._update_history_hint()

    # ------------------------------------------------------------ 写入
    def _set(self, field: str, value) -> None:
        if self._loading:
            return
        s = get_settings()
        if getattr(s, field, None) == value:
            return
        setattr(s, field, value)
        self._sync_dependents()
        self._save_timer.start()

    def _on_opacity(self, v: int) -> None:
        # 拖动时直接改窗口透明度，保存与其余设置的应用走防抖
        if not self._loading:
            self.window().setWindowOpacity(v / 100.0)
        self._set("window_opacity", v)

    def _on_autostart(self, on: bool) -> None:
        if self._loading:
            return
        ok = optimizer.set_autostart(on)
        actual = optimizer.autostart_enabled()
        self.autostart_card.setChecked(actual)
        get_settings().autostart = actual
        self._save_timer.start()
        if ok is False or actual != on:
            notify(self, "warning", "开机自启设置失败", "可能被安全软件拦截，请稍后重试")

    def _commit(self) -> None:
        s = get_settings()
        s.clamp()
        s.save()
        if self.on_changed:
            self.on_changed()

    def _reset(self) -> None:
        box = MessageBox("恢复默认设置",
                         "确定将全部选项恢复为默认值吗？此操作无法撤销。", self.window())
        box.yesButton.setText("恢复默认")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        self._save_timer.stop()
        s = reset_settings()
        s.autostart = optimizer.autostart_enabled()
        s.save()
        self.load_values()
        self.window().setWindowOpacity(s.window_opacity / 100.0)
        if self.on_changed:
            self.on_changed()
        notify(self, "success", "已恢复默认设置")

    def hideEvent(self, e) -> None:
        # 离开页面时立即落盘，不等防抖
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._commit()
        super().hideEvent(e)
