"""硬件信息按需读取。Windows 未提供的数据保持空缺，刷新时保留上次结果。"""
import math
import re
import sys
from datetime import datetime
from functools import partial
from threading import Event

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, FlowLayout, FluentIcon as FIF, PushButton, SimpleCardWidget,
    SearchLineEdit, StrongBodyLabel, TransparentToolButton, isDarkTheme, qconfig,
)

from core.hardware import HardwareInfo, read_hardware
from ui.common import StatusPill, hline, notify
from ui.feature_base import FeaturePage
from ui.storage_page import icon_pixmap
from ui.widgets import ElidedCaptionLabel, ElidedStrongLabel, num_font, resolve_color, ui_font


_ICONS = {"主板": FIF.IOT, "处理器": FIF.SPEED_HIGH, "显卡": FIF.GAME,
          "内存条": FIF.TILES, "硬盘": FIF.FOLDER, "显示器": FIF.PROJECTOR}
_COLORS = {"主板": "CHART_GPU", "处理器": "CHART_CPU", "显卡": "CHART_NET_UP",
           "内存条": "CHART_MEM", "硬盘": "CHART_DISK", "显示器": "CHART_NET_DOWN"}
_MUTED = (QColor("#5B6779"), QColor("#AAB4C3"))


# ---------------------------------------------------------------- 共用部件（电池页也在用）
class IconTile(QWidget):
    """圆角浅色底 + Fluent 图标，颜色在绘制时按主题解析。"""

    def __init__(self, icon, color: str = "PRIMARY", size: int = 32, parent=None):
        super().__init__(parent)
        self._icon, self._color = icon, color
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = float(self.width())
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color(self._color, 48 if isDarkTheme() else 28))
        p.drawRoundedRect(QRectF(0, 0, s, s), s * .26, s * .26)
        pad = s * .26
        p.drawPixmap(QRectF(pad, pad, s - 2 * pad, s - 2 * pad).toRect(),
                     icon_pixmap(self._icon, resolve_color(self._color), int(s - 2 * pad),
                                 self.devicePixelRatioF()))
        p.end()


class SkeletonCard(SimpleCardWidget):
    """加载占位卡：按最终布局的形状绘制灰色块，透明度随页面脉冲相位变化。

    ``blocks`` 为 (x, y, w, h, radius)：x 为负数时从右边缘计算，w 为负数时表示
    延伸到距右边缘 |w| 处；w 会被限制在卡片内。
    """

    def __init__(self, height: int, blocks, parent=None):
        super().__init__(parent)
        self.phase = 0.0
        self._blocks = blocks
        self.setFixedHeight(height)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        c = resolve_color("TRACK")
        c.setAlphaF(0.5 + 0.5 * self.phase)
        p.setBrush(c)
        width = self.width()
        for x, y, w, h, r in self._blocks:
            x = width + x if x < 0 else x
            w = width + w - x if w < 0 else min(w, width - x - 18)
            if w > 4:
                p.drawRoundedRect(QRectF(x, y, w, h), r, r)
        p.end()


class Pulse:
    """页面可见且显示骨架时驱动 SkeletonCard 的呼吸动画。"""

    def __init__(self, owner: QWidget, cards):
        self.cards = list(cards)
        self.t = 0.0
        self.timer = QTimer(owner)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._tick)

    def sync(self, running: bool) -> None:
        if running and not self.timer.isActive():
            self.timer.start()
        elif not running:
            self.timer.stop()

    def _tick(self) -> None:
        self.t += 0.06
        phase = (math.sin(self.t * 4.2) + 1) / 2
        for card in self.cards:
            card.phase = phase
            card.update()


class MasonryGrid(QWidget):
    """按宽度决定列数，每张卡保持自然高度，依次放入当前最矮的一列（瀑布流）。

    接口与 ``ResponsiveGrid`` 一致：``widgets()``、``set_widgets()``、``_cols``。
    """

    def __init__(self, min_col_width: int = 370, max_cols: int = 2, spacing: int = 12,
                 parent=None):
        super().__init__(parent)
        self._min, self._max, self._sp = min_col_width, max_cols, spacing
        self._items: list[QWidget] = []
        self._cols = 0
        self._pending = False
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setFixedHeight(0)

    def widgets(self) -> list[QWidget]:
        return list(self._items)

    def set_widgets(self, widgets) -> None:
        for w in self._items:
            w.removeEventFilter(self)
        self._items = list(widgets)
        for w in self._items:
            w.setParent(self)
            w.installEventFilter(self)
            w.show()
        self._relayout()

    def _columns(self) -> int:
        w = self.width() if self.width() > 50 else 1000
        return max(1, min(self._max, (w + self._sp) // (self._min + self._sp)))

    @staticmethod
    def _height_for(w: QWidget, width: int) -> int:
        if w.minimumHeight() == w.maximumHeight():
            return w.minimumHeight()
        lay = w.layout()
        if lay is not None and lay.hasHeightForWidth():
            return max(lay.totalHeightForWidth(width), w.minimumSizeHint().height())
        return max(w.sizeHint().height(), w.minimumSizeHint().height())

    def _relayout(self) -> None:
        self._pending = False
        cols = self._cols = self._columns()
        width = max(1, self.width())
        col_w = (width - self._sp * (cols - 1)) / cols
        heights = [0] * cols
        for w in self._items:
            c = heights.index(min(heights))
            x = round(c * (col_w + self._sp))
            right = width if c == cols - 1 else round(c * (col_w + self._sp) + col_w)
            h = self._height_for(w, right - x)
            w.setGeometry(x, heights[c], right - x, h)
            heights[c] += h + self._sp
        total = max(0, max(heights) - self._sp) if self._items else 0
        if self.height() != total:
            self.setFixedHeight(total)

    def _schedule(self) -> None:
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self._relayout)

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if e.type() == QEvent.LayoutRequest and obj in self._items:
            self._schedule()
        return False

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if e.oldSize().width() != e.size().width():
            self._relayout()


# ---------------------------------------------------------------- 硬件页部件
class SpecChip(QWidget):
    """「标签  数值」小胶囊，用于电脑型号卡下方的关键规格。"""

    def __init__(self, label: str, value: str, parent=None):
        super().__init__(parent)
        self._label, self._value = label, value
        self._lf = ui_font(12)
        self._vf = num_font(13, QFont.Weight.DemiBold)
        self._vf.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        w = (QFontMetricsF(self._lf).horizontalAdvance(label)
             + QFontMetricsF(self._vf).horizontalAdvance(value) + 34)
        self.setFixedSize(QSize(int(w), 30))
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        p.setPen(QPen(resolve_color("BORDER"), 1))
        p.setBrush(resolve_color("CARD_ALT"))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        lw = QFontMetricsF(self._lf).horizontalAdvance(self._label)
        p.setFont(self._lf)
        p.setPen(resolve_color("TEXT_SUB"))
        p.drawText(QRectF(12, 0, lw + 2, self.height()), Qt.AlignLeft | Qt.AlignVCenter, self._label)
        p.setFont(self._vf)
        p.setPen(resolve_color("TEXT"))
        p.drawText(QRectF(12 + lw + 8, 0, self.width(), self.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self._value)
        p.end()


class CategoryCard(SimpleCardWidget):
    """一类硬件：图标、标题、数量徽标；每台设备为加粗主行 + 弱化规格行。"""

    def __init__(self, category: str, devices, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(IconTile(_ICONS.get(category, FIF.TILES), _COLORS.get(category, "PRIMARY"), 30))
        head.addWidget(StrongBodyLabel(category))
        head.addStretch(1)
        if devices:
            head.addWidget(StatusPill(str(len(devices)), "blue"))
            copy = TransparentToolButton(FIF.COPY)
            copy.setFixedSize(30, 30)
            copy.setAccessibleName("复制" + category + "信息")
            copy.setToolTip(copy.accessibleName())
            copy.clicked.connect(lambda: self._copy_group(category, devices))
            head.addWidget(copy)
        lay.addLayout(head)
        if not devices:
            empty = CaptionLabel("系统未上报此类硬件")
            empty.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
            lay.addWidget(empty)
        for index, (title, specs) in enumerate(devices):
            if index:
                lay.addWidget(hline())
            col = QVBoxLayout()
            col.setSpacing(3)
            name = ElidedStrongLabel()
            name.setTextFormat(Qt.PlainText)
            name.setText(title)
            col.addWidget(name)
            detail = ElidedCaptionLabel()
            detail.setTextFormat(Qt.PlainText)
            detail.setTextColor(*_MUTED)
            detail.setText(specs or "无更多规格信息")
            col.addWidget(detail)
            lay.addLayout(col)

    def _copy_group(self, category, devices):
        summary = HardwareInfo("", {category: devices}).summary()
        QApplication.clipboard().setText(summary)
        notify(self, "success", "已复制" + category + "信息", duration=1400)


def _numbers(pattern: str, texts) -> list[float]:
    out = []
    for text in texts:
        m = re.search(pattern, text or "")
        if m:
            out.append(float(m.group(1)))
    return out


def _trim(n: float) -> str:
    return f"{n:.2f}".rstrip("0").rstrip(".")


def _os_text() -> str:
    try:
        v = sys.getwindowsversion()
    except AttributeError:
        return ""
    name = "Windows 11" if v.major == 10 and v.build >= 22000 else f"Windows {v.major}"
    return f"{name} · 版本 {v.build}"


def spec_chips(info: HardwareInfo) -> list[tuple[str, str]]:
    """从已脱敏的设备规格行中提取关键规格（核心/线程、内存、存储、分辨率）。"""
    g = info.groups
    chips = []
    cpu = [d for _n, d in g.get("处理器", [])]
    cores, threads = _numbers(r"(\d+) 核", cpu), _numbers(r"(\d+) 线程", cpu)
    if cores or threads:
        parts = ([f"{sum(cores):g} 核"] if cores else []) + ([f"{sum(threads):g} 线程"] if threads else [])
        chips.append(("处理器", " ".join(parts)))
    ram = _numbers(r"([\d.]+) GB", [d for _n, d in g.get("内存条", [])])
    if ram:
        chips.append(("内存", f"{sum(ram):g} GB"))
    disks = _numbers(r"([\d.]+) GB", [d for _n, d in g.get("硬盘", [])])
    if disks:
        total = sum(disks)
        size = f"{_trim(total / 1000)} TB" if total >= 1000 else f"{total:.0f} GB"
        chips.append(("存储", f"{size}" + (f" · {len(disks)} 块" if len(disks) > 1 else "")))
    for _n, d in g.get("显卡", []):
        m = re.search(r"(\d+) × (\d+)", d or "")
        if m:
            hz = re.search(r"(\d+) Hz", d)
            chips.append(("分辨率", f"{m.group(1)} × {m.group(2)}" + (f" @ {hz.group(1)} Hz" if hz else "")))
            break
    return chips


def _header_line(info: HardwareInfo) -> str:
    boards = info.groups.get("主板", [])
    parts = []
    if boards:
        name, detail = boards[0]
        if name and name != "主板":
            parts.append(f"主板 {name}")
        m = re.search(r"BIOS ([^·]+)", detail or "")
        if m:
            parts.append(f"BIOS {m.group(1).strip()}")
    os_text = _os_text()
    if os_text:
        parts.append(os_text)
    return "  ·  ".join(parts)


# ---------------------------------------------------------------- 页面
class HardwarePage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__("hardware", "硬件信息", "查看本机主要部件及驱动信息", parent)
        self.cancel = Event()
        self.info = None
        self._cards = {}
        self.search = SearchLineEdit()
        self.search.setFixedWidth(230)
        self.search.setPlaceholderText("型号或规格  Ctrl+F")
        self.search.setAccessibleName("筛选硬件信息")
        self.search.setToolTip("筛选硬件类别、型号或规格，可用空格组合关键词")
        self.search.textChanged.connect(self._filter)
        self.actions.addWidget(self.search)
        QShortcut(QKeySequence.Find, self, self._focus_search, context=Qt.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(Qt.Key_Escape), self.search, self.search.clear,
                  context=Qt.WidgetWithChildrenShortcut)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        self.actions.addWidget(self.refresh_btn)

        # 摘要头卡
        self.summary_card = SimpleCardWidget()
        outer = QVBoxLayout(self.summary_card)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(IconTile(FIF.APPLICATION, "PRIMARY", 52), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.kicker = CaptionLabel("电脑型号")
        self.kicker.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        col.addWidget(self.kicker)
        self.model = ElidedStrongLabel("正在读取…")
        self.model.setTextFormat(Qt.PlainText)
        f = self.model.font()
        f.setPixelSize(20)
        f.setWeight(QFont.Weight.DemiBold)
        self.model.setFont(f)
        col.addWidget(self.model)
        self.sub = ElidedCaptionLabel("")
        self.sub.setTextFormat(Qt.PlainText)
        self.sub.setTextColor(*_MUTED)
        col.addWidget(self.sub)
        top.addLayout(col, 1)
        side = QVBoxLayout()
        side.setSpacing(6)
        self.copy_btn = PushButton(FIF.COPY, "复制配置")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy)
        side.addWidget(self.copy_btn, 0, Qt.AlignRight)
        self.updated = CaptionLabel("")
        self.updated.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        side.addWidget(self.updated, 0, Qt.AlignRight)
        side.addStretch(1)
        top.addLayout(side)
        outer.addLayout(top)
        self.chips_host = QWidget()
        self.chips = FlowLayout(self.chips_host, needAni=False)
        self.chips.setContentsMargins(68, 0, 0, 0)
        self.chips.setHorizontalSpacing(8)
        self.chips.setVerticalSpacing(8)
        outer.addWidget(self.chips_host)
        self.chips_host.hide()
        self.vbox.addWidget(self.summary_card)

        self.grid = MasonryGrid(min_col_width=370, max_cols=2)
        self.vbox.addWidget(self.grid)
        self.no_match = CaptionLabel("没有匹配的部件。请更换关键词，或按 Esc 清空搜索。")
        self.no_match.setAlignment(Qt.AlignCenter)
        self.no_match.setTextColor(*_MUTED)
        self.no_match.setMinimumHeight(70)
        self.no_match.hide()
        self.vbox.addWidget(self.no_match)

        # 加载骨架：头卡 + 六张高度不一的分类卡
        head_sk = SkeletonCard(145, [(20, 18, 52, 52, 13), (88, 22, 64, 10, 5), (88, 42, 260, 18, 7),
                                     (88, 70, 220, 10, 5), (-126, 18, 106, 32, 6), (-102, 58, 82, 10, 5),
                                     (88, 98, 148, 30, 15), (244, 98, 92, 30, 15), (344, 98, 100, 30, 15),
                                     (452, 98, 200, 30, 15)])
        cards = [head_sk]
        heights = (104, 104, 104, 172, 104, 104)
        tiles = []
        for h in heights:
            blocks = [(18, 16, 30, 30, 8), (60, 24, 64, 13, 6), (-62, 20, 44, 22, 11)]
            y = 60
            while y + 40 <= h:
                blocks += [(18, y, 220, 12, 6), (18, y + 20, 160, 10, 5)]
                y += 68
            tiles.append(SkeletonCard(h, blocks))
        cards += tiles
        self.head_skeleton = head_sk
        self.skeleton = MasonryGrid(min_col_width=370, max_cols=2)
        self.skeleton.set_widgets(tiles)
        self.vbox.addWidget(head_sk)
        self.vbox.addWidget(self.skeleton)
        self._pulse = Pulse(self, cards)
        self._show_loading(False)
        self.summary_card.hide()

    # ------------------------------------------------------------ 状态
    def _show_loading(self, on: bool) -> None:
        self.head_skeleton.setVisible(on)
        self.skeleton.setVisible(on)
        if on:
            self.summary_card.hide()
            self.grid.hide()
        self._pulse.sync(on and self.isVisible())

    def showEvent(self, event):
        super().showEvent(event)
        if self.info is None:
            self.refresh()
        self._pulse.sync(self.skeleton.isVisible())

    def hideEvent(self, event):
        self._pulse.sync(False)
        super().hideEvent(event)

    def refresh(self):
        if self._tasks or self.cancel.is_set():
            return
        self.status.setText("正在读取硬件信息…")
        if self.info is None:
            self._show_loading(True)
        self.run(partial(read_hardware, cancel=self.cancel), self._render,
                 self.refresh_btn, on_error=self._failed)

    def _failed(self, _message):
        if self.cancel.is_set():
            return
        self._show_loading(False)
        self.summary_card.show()
        if self.info is None:
            self.model.setText("未能读取硬件信息")
            self.sub.setText("请确认 Windows Management Instrumentation 服务正在运行，然后点击刷新。")
            self.sub.show()
            self.updated.setText("")
            self.copy_btn.setEnabled(False)
            self.chips.takeAllWidgets()
            self.chips_host.hide()
            self.grid.hide()
        self.status.setText("硬件查询失败，请检查 Windows 管理服务后重试。" +
                            (" 下方保留上次结果。" if self.info is not None else ""))

    def _render(self, info: HardwareInfo):
        if self.cancel.is_set():
            return
        if not info.summary() and self.info is not None:
            self._failed("")
            return
        self._show_loading(False)
        self.summary_card.show()
        self.updated.setText(f"更新于 {datetime.now():%H:%M:%S}")
        if self.info == info:
            self._filter()
            return
        self.info = info
        self.model.setText(info.model or "系统未上报电脑型号")
        self.sub.setText(_header_line(info))
        self.sub.setVisible(bool(self.sub.fullText()))
        self.copy_btn.setEnabled(bool(info.summary()))
        self.chips.takeAllWidgets()
        chips = spec_chips(info)
        for label, value in chips:
            self.chips.addWidget(SpecChip(label, value))
        self.chips_host.setVisible(bool(chips))

        old = self._cards
        self._cards = {}
        for category, devices in info.groups.items():
            self._cards[category] = CategoryCard(category, devices, self.grid)
        self._filter()
        for card in old.values():
            card.hide()
            card.deleteLater()

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()
        self.ensureWidgetVisible(self.search)

    def _filter(self, *_):
        if self.info is None:
            return
        words = self.search.text().casefold().split()
        aliases = {"主板": "bios", "处理器": "cpu", "显卡": "gpu", "内存条": "ram",
                   "硬盘": "disk 存储", "显示器": "monitor 屏幕"}
        cards = []
        for category, card in self._cards.items():
            specs = self.info.groups[category]
            text = " ".join([category, aliases.get(category, ""),
                             *[f"{name} {detail}" for name, detail in specs]]).casefold()
            match = all(word in text for word in words)
            card.setVisible(match)
            if match:
                cards.append(card)
        if cards != self.grid.widgets():
            self.grid.set_widgets(cards)
        self.grid.setVisible(bool(cards))
        self.no_match.setVisible(bool(words) and not cards)
        if not self.info.summary():
            self.status.setText("未能读取硬件信息，请检查 Windows 管理服务后重试。")
        elif words:
            self.status.setText(f"匹配 {len(cards)} / {len(self._cards)} 类部件 · 复制配置包含全部部件")
        else:
            self.status.setText("配置摘要只含型号与规格，不含序列号和账户信息。")

    def _copy(self):
        if self.info is not None and self.info.summary():
            QApplication.clipboard().setText(self.info.summary())
            self.status.setText("已复制硬件配置，不含设备序列号和账户信息。")

    def can_release(self) -> bool:
        return not self._tasks

    def shutdown(self):
        self.cancel.set()
        self._pulse.sync(False)
