"""页面骨架与通用部件（基于 PySide6-Fluent-Widgets）。

所有页面都继承 ``BasePage``：统一的标题区、滚动容器、内容边距与卡片样式，
耗时任务统一用 ``TaskWorker`` 放到后台线程，
结果用 ``notify`` 以 Fluent InfoBar 的形式反馈。
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, QThread, Signal, QRectF, QSize
from PySide6.QtGui import QPainter, QColor, QFont, QPen
from PySide6.QtWidgets import (
    QWidget, QBoxLayout, QVBoxLayout, QHBoxLayout, QFrame, QSizePolicy, QGridLayout,
)
from qfluentwidgets import (
    ScrollArea, TitleLabel, CaptionLabel, StrongBodyLabel, BodyLabel,
    SimpleCardWidget, InfoBar, InfoBarPosition, IconWidget, qconfig, ToolButton, FluentIcon,
)

from ui import theme
from core.config import get_settings


# ---------------------------------------------------------------- 后台任务
class TaskWorker(QThread):
    """在后台线程执行任意函数。

    用法::

        self._w = TaskWorker(core.disk_cleaner.scan)
        self._w.done.connect(self._on_scan)
        self._w.failed.connect(lambda msg: notify(self, "error", "扫描失败", msg))
        self._w.start()

    需要进度时，被调函数可接收 ``progress`` 关键字参数（调用 ``progress(str)``）；
    传 ``with_progress=True`` 时会自动注入，对应信号为 ``progress``。
    注意保留对 worker 的引用，避免线程运行中被回收。
    """

    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, fn: Callable[..., Any], *args, with_progress: bool = False,
                 parent=None, **kwargs):
        super().__init__(parent)
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        if with_progress:
            self._kwargs["progress"] = self.progress.emit

    def run(self) -> None:
        try:
            self.done.emit(self._fn(*self._args, **self._kwargs))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{exc.__class__.__name__}: {exc}")


# ---------------------------------------------------------------- 通知
def notify(widget: QWidget, kind: str, title: str, content: str = "",
           duration: int = 2600) -> None:
    """在主窗口右上角弹出 Fluent 通知条。kind: success / info / warning / error。"""
    host = widget.window() if widget is not None else None
    factory = {
        "success": InfoBar.success,
        "info": InfoBar.info,
        "warning": InfoBar.warning,
        "error": InfoBar.error,
    }.get(kind, InfoBar.info)
    factory(
        title=title,
        content=content,
        orient=Qt.Horizontal,
        isClosable=True,
        position=InfoBarPosition.TOP_RIGHT,
        duration=duration,
        parent=host,
    )


# ---------------------------------------------------------------- 页面骨架
class BasePage(ScrollArea):
    """统一页面：标题 + 副标题 + 右侧操作区 + 可滚动内容。

    - ``self.vbox``：内容主布局，向其中 addWidget 卡片即可。
    - ``self.actions``：标题行右侧的水平布局，放页面级按钮。
    """

    def __init__(self, object_name: str, title: str, subtitle: str = "",
                 parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.view = QWidget()
        self.view.setObjectName("PageView")
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.enableTransparentBackground()

        root = QVBoxLayout(self.view)
        root.setContentsMargins(32, 22, 32, 28)
        root.setSpacing(16)

        head = self._page_header = QBoxLayout(QBoxLayout.LeftToRight)
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title_label = TitleLabel(title)
        titles.addWidget(self.title_label)
        self.subtitle_label = CaptionLabel(subtitle)
        self.subtitle_label.setTextColor(QColor("#52657D"), QColor("#B7C6DA"))
        self.subtitle_label.setWordWrap(True)
        if subtitle:
            titles.addWidget(self.subtitle_label)
        head.addLayout(titles, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        head.addLayout(self.actions)
        root.addLayout(head)

        self.vbox = QVBoxLayout()
        self.vbox.setSpacing(16)
        root.addLayout(self.vbox)
        root.addStretch(1)
        self._top_button = None
        self.verticalScrollBar().valueChanged.connect(self._sync_top_button)
        self.apply_page_layout()

    def _sync_top_button(self, *_):
        viewport = self.viewport()
        show = self.verticalScrollBar().value() > max(300, viewport.height() * .85)
        if show and self._top_button is None:
            button = ToolButton(FluentIcon.UP, viewport)
            button.setFixedSize(36, 36)
            button.setAccessibleName("回到顶部")
            button.setToolTip("回到顶部")
            button.clicked.connect(lambda: self.verticalScrollBar().setValue(0))
            self._top_button = button
        if self._top_button is not None:
            if show:
                self._top_button.move(viewport.width() - 56, viewport.height() - 54)
                self._top_button.raise_()
            self._top_button.setVisible(show)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_page_layout()
        self._sync_top_button()

    def apply_page_layout(self):
        if not hasattr(self, "_page_header"):
            return
        width = self.viewport().width()
        compact = get_settings().compact
        side = 16 if compact or width < 800 else 24 if width < 1120 else 32
        top, gap = (12, 10) if compact else (22, 16)
        root = self.view.layout()
        if root.getContentsMargins() != (side, top, side, 28):
            root.setContentsMargins(side, top, side, 28)
        if root.spacing() != gap:
            root.setSpacing(gap)
            self.vbox.setSpacing(gap)
        max_actions = width - side * 2 - max(240, self.title_label.sizeHint().width()) - 16
        wrap = self.actions.minimumSize().width() > max_actions
        direction = QBoxLayout.TopToBottom if wrap else QBoxLayout.LeftToRight
        if self._page_header.direction() != direction:
            self._page_header.setDirection(direction)
            self._page_header.setStretch(0, 0 if wrap else 1)

    def enableTransparentBackground(self) -> None:  # noqa: N802 (Qt 风格)
        self.setStyleSheet("QScrollArea{background: transparent; border: none;}")
        self.view.setStyleSheet("QWidget#PageView{background: transparent;}")


# ---------------------------------------------------------------- 卡片
class SurfaceCard(SimpleCardWidget):
    """统一不透明底色，键盘焦点和可点击区域随强调色变化。"""

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            interactive = self.focusPolicy() != Qt.NoFocus
            focused = interactive and self.hasFocus()
            hovered = interactive and self.underMouse()
            edge = theme.accent() if focused else theme.BORDER_STRONG if hovered else theme.BORDER
            painter.setPen(QPen(QColor(edge), 2 if focused else 1))
            painter.setBrush(QColor(theme.CARD_ALT if hovered else theme.CARD))
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            painter.drawRoundedRect(r, theme.RADIUS_CARD, theme.RADIUS_CARD)


class Card(SurfaceCard):
    """带标题行的卡片。``self.body`` 为内容布局，``self.head_right`` 放右侧部件。"""

    def __init__(self, title: str = "", hint: str = "", icon=None,
                 padding: int = 18, spacing: int = 12, parent=None):
        super().__init__(parent)
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(padding, padding - 2, padding, padding)
        self._outer.setSpacing(spacing)

        self.head = QHBoxLayout()
        self.head.setSpacing(8)
        if icon is not None:
            iw = IconWidget(icon)
            iw.setFixedSize(16, 16)
            self.head.addWidget(iw)
        self.title_label = StrongBodyLabel(title)
        self.head.addWidget(self.title_label)
        # head 还没装到卡片上，提前显示无父控件的标签会创建独立窗口。
        self.hint_label = CaptionLabel(hint, self)
        self.hint_label.setTextColor(QColor("#63758D"), QColor("#98A9C0"))
        self.hint_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.head.addWidget(self.hint_label)
        self.hint_label.setVisible(bool(hint))
        self.head.addStretch(1)
        self.head_right = QHBoxLayout()
        self.head_right.setSpacing(8)
        self.head.addLayout(self.head_right)
        if title or hint or icon is not None:
            self._outer.addLayout(self.head)

        self.body = QVBoxLayout()
        self.body.setSpacing(spacing)
        self._outer.addLayout(self.body)

    def set_hint(self, text: str) -> None:
        if self.hint_label.text() == text:
            return
        self.hint_label.setText(text)
        self.hint_label.setVisible(bool(text))


class StatusPill(QWidget):
    """自绘状态胶囊（正常 / 偏高 / 过高 或任意文本），随主题换色。"""

    def __init__(self, text: str = "", kind: str = "green", parent=None):
        super().__init__(parent)
        self._text = text
        self._kind = kind
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        qconfig.themeChanged.connect(self.update)
        self._relayout()

    def set_percent(self, percent: float) -> None:
        text, _fg, _bg = theme.status_level(percent)
        kind = {"正常": "green", "偏高": "amber", "过高": "red"}[text]
        self.set_state(text, kind)

    def set_state(self, text: str, kind: str) -> None:
        if text == self._text and kind == self._kind:
            return
        self._text, self._kind = text, kind
        self._relayout()
        self.update()

    def _relayout(self) -> None:
        f = QFont(self.font())
        f.setPixelSize(11)
        f.setBold(True)
        self._font = f
        from PySide6.QtGui import QFontMetrics
        w = QFontMetrics(f).horizontalAdvance(self._text) + 20
        self.setFixedSize(QSize(max(w, 28), 22))

    def paintEvent(self, _e) -> None:
        fg_key, bg_key = {
            "green": ("GREEN", "GREEN_SOFT"),
            "amber": ("AMBER", "AMBER_SOFT"),
            "red": ("RED", "RED_SOFT"),
            "blue": ("CHART_CPU", "PRIMARY_SOFT"),
            "gray": ("TEXT_SUB", "TRACK"),
        }.get(self._kind, ("TEXT_SUB", "TRACK"))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.color(bg_key)))
        r = QRectF(self.rect())
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QColor(theme.color(fg_key)))
        p.setFont(self._font)
        p.drawText(r, Qt.AlignCenter, self._text)
        p.end()


class KeyValueGrid(QWidget):
    """两列「标签 — 数值」网格，适合信息卡。``set(key, value)`` 更新数值。"""

    def __init__(self, keys: list[str], parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(9)
        self._values: dict[str, BodyLabel] = {}
        for row, key in enumerate(keys):
            k = CaptionLabel(key)
            k.setTextColor(QColor("#6B7280"), QColor("#9AA3B2"))
            v = BodyLabel("—")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            f = v.font()
            f.setWeight(QFont.Weight.DemiBold)
            v.setFont(f)
            grid.addWidget(k, row, 0)
            grid.addWidget(v, row, 1)
            self._values[key] = v
        grid.setColumnStretch(1, 1)

    def set(self, key: str, value: str) -> None:
        lab = self._values.get(key)
        if lab is not None and lab.text() != value:
            lab.setText(value)
            lab.setToolTip(value if len(value) > 24 else "")


def hline() -> QFrame:
    """细分割线（随主题换色）。"""
    line = _HLine()
    return line


class _HLine(QFrame):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BORDER))
        p.end()
