"""实用工具共用部件：工具磁贴、详情页头、双栏布局、拖放区、倒计时圆环、选项胶囊等。

约定
----
- 中性色一律在 ``paintEvent`` 中读取 ``theme``，切换深浅色后 ``update()`` 即可换色。
- 每个工具详情视图继承 ``ToolView``：后台任务用 ``self.run``，离开工具时 hub 会调用
  ``on_leave`` 释放预览等大对象，再次进入时调用 ``on_enter``。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QRectF, QSize, Signal, QEvent, QObject, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QFontDatabase, QFontMetrics
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QBoxLayout, QSizePolicy, QFileDialog, QApplication,
    QButtonGroup,
)
from qfluentwidgets import (
    CaptionLabel, BodyLabel, StrongBodyLabel, SubtitleLabel, TitleLabel, PushButton,
    PrimaryPushButton, TransparentPushButton, TransparentToolButton, PillPushButton,
    IndeterminateProgressRing, FluentIcon as FIF, isDarkTheme, qconfig, ToolTipFilter,
    ToolTipPosition, ComboBox,
)

from ui import theme
from ui.common import Card, StatusPill, TaskWorker, notify
from ui.feature_base import DetailCard
from ui.widgets.components import (
    ElidedBodyLabel, ElidedCaptionLabel, ElidedStrongLabel, num_font, ui_font,
)

# 每个工具的徽章颜色（主题令牌，绘制时解析，深色下自动提亮）
TOOL_COLORS = {
    "translate": "CHART_GPU",
    "ocr": "CHART_CPU",
    "clipboard": "CHART_MEM",
    "convert": "CHART_CPU",
    "image": "CHART_MEM",
    "hash": "GREEN",
    "rename": "CHART_DISK",
    "listing": "CHART_NET_DOWN",
    "owners": "CHART_NET_UP",
    "floating": "CHART_GPU",
    "color": "CHART_NET_UP",
    "awake": "AMBER",
    "topmost": "CHART_CPU",
    "audio": "CHART_MEM",
    "reminder": "CHART_GPU",
}


def tool_color(key: str) -> QColor:
    return QColor(theme.color(TOOL_COLORS.get(key, "CHART_CPU")))


def mono_font(px: int = 15, weight=QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(["Cascadia Mono", "Consolas", "Courier New"])
    f.setStyleHint(QFont.Monospace)
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def caption(text: str = "", wrap: bool = True) -> CaptionLabel:
    lab = CaptionLabel(text)
    lab.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
    lab.setWordWrap(wrap)
    return lab


def fmt_size(n: float) -> str:
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "KB" else f"{n:.1f} {unit}"
    return f"{n:.1f} TB"


def copy_text(widget: QWidget, text: str, what: str = "内容") -> None:
    if not text:
        return
    QApplication.clipboard().setText(text)
    notify(widget, "success", "已复制", f"{what}已复制到剪贴板", duration=1600)


def tip(widget: QWidget, text: str) -> QWidget:
    widget.setToolTip(text)
    widget.installEventFilter(ToolTipFilter(widget, 300, ToolTipPosition.TOP))
    return widget


# ================================================================ 图标徽章
class IconBadge(QWidget):
    """圆角方块 + 工具色图标；底色为工具色的淡色，深浅色主题下都清晰。"""

    def __init__(self, icon, key: str, size: int = 40, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._key = key
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def set_icon(self, icon, key: str) -> None:
        self._icon, self._key = icon, key
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = tool_color(self._key)
        bg = QColor(c)
        bg.setAlpha(52 if isDarkTheme() else 30)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        r = QRectF(self.rect())
        p.drawRoundedRect(r, r.width() * 0.26, r.width() * 0.26)
        side = r.width() * 0.5
        icon_rect = QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side)
        try:
            self._icon.render(p, icon_rect, fill=c.name())
        except Exception:  # noqa: BLE001  (非 SVG 图标退回默认着色)
            self._icon.icon().paint(p, icon_rect.toRect())
        p.end()


# ================================================================ 工具磁贴
class StarButton(TransparentToolButton):
    """收藏按钮：未收藏为描边星，收藏后为实心琥珀色星。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._on = False
        self.setFixedSize(32, 32)

    def set_on(self, on: bool) -> None:
        self._on = on
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        color = QColor(theme.AMBER if self._on else theme.TEXT_SUB)
        if not self.isEnabled():
            color.setAlpha(90)
        draw_star(p, QPointF(self.width() / 2, self.height() / 2), 7.5, color, self._on)
        p.end()


class ToolTile(DetailCard):
    """启动器磁贴：彩色图标徽章 + 标题 + 一行说明 + 可选状态胶囊；整块可点击。

    继承 ``DetailCard`` 以沿用其点击 / 键盘（Enter、Space）激活约定，但不使用其
    「查看」按钮布局，因此直接初始化到 SimpleCardWidget 层。
    """

    favoriteRequested = Signal(str)

    def __init__(self, key: str, title: str, icon, description: str, activate, parent=None):
        from qfluentwidgets import SimpleCardWidget
        SimpleCardWidget.__init__(self, parent)
        self.key = key
        self._hover = False
        self._pressed = False
        self.setClickEnabled(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(76)
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(title)
        self.setAccessibleDescription(description)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 8, 12)
        lay.setSpacing(10)
        self.badge = IconBadge(icon, key, 42)
        lay.addWidget(self.badge, 0, Qt.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_label = StrongBodyLabel(title)
        top.addWidget(self.title_label)
        self.chip = StatusPill("", "gray")
        self.chip.hide()
        top.addWidget(self.chip)
        top.addStretch(1)
        text.addLayout(top)
        self.desc_label = ElidedCaptionLabel(description)
        self.desc_label.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        text.addWidget(self.desc_label)
        lay.addLayout(text, 1)
        self.star = StarButton(self)
        self.star.setFocusPolicy(Qt.NoFocus)
        self.star.clicked.connect(lambda: self.favoriteRequested.emit(self.key))
        lay.addWidget(self.star)
        self.clicked.connect(activate)

    def set_favorite(self, active: bool) -> None:
        self.star.set_on(active)
        action = "取消收藏" if active else "收藏"
        self.star.setAccessibleName(action + self.title_label.text())
        self.star.setToolTip(action + " (Ctrl+D)")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_D and event.modifiers() == Qt.ControlModifier:
            self.favoriteRequested.emit(self.key)
            event.accept()
            return
        super().keyPressEvent(event)

    def set_chip(self, text: str = "", kind: str = "gray") -> None:
        if text:
            self.chip.set_state(text, kind)
        self.chip.setVisible(bool(text))

    # ---- 交互状态
    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = self._pressed = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(e)

    def focusInEvent(self, e) -> None:
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:
        self.update()
        super().focusOutEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = QColor(theme.CARD)
        if self._pressed:
            bg = QColor(theme.CARD_ALT).darker(104 if not dark else 96)
        elif self._hover:
            bg = QColor(theme.CARD_ALT)
            if dark:
                bg = bg.lighter(108)
        border = QColor(theme.BORDER_STRONG if self._hover else theme.BORDER)
        p.setPen(QPen(border, 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 8, 8)
        if self.hasFocus() and self.focusPolicy() != Qt.NoFocus and self._keyboard_focus():
            pen = QPen(QColor(theme.accent()), 2)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 7, 7)
        p.end()

    def _keyboard_focus(self) -> bool:
        return QApplication.mouseButtons() == Qt.NoButton and not self._hover


# ================================================================ 详情页头
class ToolHeader(QWidget):
    """「← 返回工具列表」+ 大徽章 + 标题 / 说明 + 右侧状态区。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self.back_btn = TransparentPushButton(FIF.LEFT_ARROW, "返回工具列表")
        self.back_btn.setToolTip("返回工具列表（Esc）")
        back_row = QHBoxLayout()
        back_row.setContentsMargins(0, 0, 0, 0)
        back_row.addWidget(self.back_btn)
        back_row.addStretch(1)
        self.favorite = StarButton(self)
        self.favorite.setFocusPolicy(Qt.StrongFocus)
        back_row.addWidget(self.favorite)
        self.switcher = ComboBox(self)
        self.switcher.setAccessibleName("切换工具")
        self.switcher.setToolTip("直接切换工具，保留当前输入")
        self.switcher.setMinimumWidth(156)
        back_row.addWidget(self.switcher)
        root.addLayout(back_row)
        row = QHBoxLayout()
        row.setSpacing(16)
        self.badge = IconBadge(FIF.DEVELOPER_TOOLS, "convert", 52)
        row.addWidget(self.badge, 0, Qt.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title = TitleLabel("")
        texts.addWidget(self.title)
        self.desc = ElidedBodyLabel("")
        self.desc.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        texts.addWidget(self.desc)
        row.addLayout(texts, 1)
        self.chip = StatusPill("", "gray")
        self.chip.hide()
        row.addWidget(self.chip, 0, Qt.AlignVCenter)
        root.addLayout(row)

    def set_tool(self, key: str, title: str, icon, description: str) -> None:
        self.badge.set_icon(icon, key)
        self.title.setText(title)
        self.desc.setText(description)
        self.desc.setToolTip(description)

    def set_chip(self, text: str = "", kind: str = "gray") -> None:
        if text:
            self.chip.set_state(text, kind)
        self.chip.setVisible(bool(text))


# ================================================================ 视图基类
class ToolView(QWidget):
    """工具详情视图基类。子类在 ``__init__`` 中搭建界面。"""

    chip_changed = Signal(str, str)   # 详情页头状态胶囊（文本, 颜色）

    def __init__(self, hub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self._tasks: list[TaskWorker] = []
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    # hub 生命周期钩子
    def on_enter(self) -> None:
        pass

    def on_leave(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def run(self, fn, done, button=None, busy_text: str = "", *, progress=None,
            on_error=None, args=(), on_finished=None):
        """后台执行 ``fn``；按钮进入忙碌态（禁用 + 文案），结束后恢复。"""
        restore = None
        if button is not None:
            restore = button.text()
            button.setEnabled(False)
            if busy_text:
                button.setText(busy_text)
        worker = TaskWorker(fn, *args, with_progress=progress is not None)
        self._tasks.append(worker)
        self.chip_changed.emit("处理中", "blue")
        worker.done.connect(done)
        worker.failed.connect(on_error or (lambda msg: notify(self, "error", "操作失败", msg)))
        if progress is not None:
            worker.progress.connect(progress)

        def finished():
            if button is not None:
                button.setEnabled(True)
                if busy_text:
                    button.setText(restore)
            if worker in self._tasks:
                self._tasks.remove(worker)
            if not self._tasks:
                self.chip_changed.emit("", "gray")
            worker.deleteLater()
        worker.finished.connect(finished)
        if on_finished is not None:
            worker.finished.connect(on_finished)
        worker.start()
        return worker

    def busy(self) -> bool:
        return any(w.isRunning() for w in self._tasks)


# ================================================================ 双栏布局
class TwoPane(QWidget):
    """宽度足够时左右并排（侧栏固定宽度），否则上下堆叠。"""

    def __init__(self, side: QWidget, main: QWidget, breakpoint: int = 860,
                 side_width: int = 360, side_first: bool = True, parent=None):
        super().__init__(parent)
        self.side, self.main = side, main
        self.breakpoint, self.side_width = breakpoint, side_width
        self.box = QBoxLayout(QBoxLayout.TopToBottom, self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(16)
        first, second = (side, main) if side_first else (main, side)
        self.box.addWidget(first, 0 if first is side else 1, Qt.AlignTop)
        self.box.addWidget(second, 0 if second is side else 1, Qt.AlignTop)
        self.wide = False

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        wide = e.size().width() >= self.breakpoint
        if wide:
            w = min(self.side_width + max(0, (e.size().width() - 1100) // 6), self.side_width + 60)
            self.side.setFixedWidth(w)
        if wide != self.wide:
            self.wide = wide
            self.box.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
            if not wide:
                self.side.setMinimumWidth(0)
                self.side.setMaximumWidth(16777215)


# ================================================================ 拖放
def local_paths(mime) -> list[str]:
    if not mime.hasUrls():
        return []
    return [os.path.normpath(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]


class DropFilter(QObject):
    """给任意控件加上「拖入文件」能力：``DropFilter(widget, callback, accept)``。"""

    def __init__(self, widget: QWidget, callback, accept=None, on_hover=None):
        super().__init__(widget)
        self._cb, self._accept, self._hover = callback, accept, on_hover
        widget.setAcceptDrops(True)
        widget.installEventFilter(self)

    def _ok(self, paths) -> bool:
        return bool(paths) and (self._accept is None or self._accept(paths))

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        t = e.type()
        if t in (QEvent.DragEnter, QEvent.DragMove):
            if self._ok(local_paths(e.mimeData())):
                e.acceptProposedAction()
                if self._hover:
                    self._hover(True)
                return True
        elif t == QEvent.DragLeave:
            if self._hover:
                self._hover(False)
        elif t == QEvent.Drop:
            if self._hover:
                self._hover(False)
            paths = local_paths(e.mimeData())
            if self._ok(paths):
                e.acceptProposedAction()
                self._cb(paths)
                return True
        return False


class DropArea(QWidget):
    """虚线拖放区。mode: file / files / dir。选中后显示文件名、大小与位置，可「更换」。"""

    picked = Signal(list)

    def __init__(self, mode: str = "file", title: str = "", hint: str = "",
                 file_filter: str = "", icon=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.file_filter = file_filter
        self._hover = self._drag = False
        self._paths: list[str] = []
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(132)
        qconfig.themeChanged.connect(self.update)
        noun = "文件夹" if mode == "dir" else "文件"

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(0)
        # 空状态
        self.empty = QWidget(self)
        el = QVBoxLayout(self.empty)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(6)
        el.addStretch(1)
        from qfluentwidgets import IconWidget
        ic = IconWidget(icon or (FIF.FOLDER if mode == "dir" else FIF.DOCUMENT), self.empty)
        ic.setFixedSize(28, 28)
        el.addWidget(ic, 0, Qt.AlignHCenter)
        el.addSpacing(4)
        t = StrongBodyLabel(title or f"拖入{noun}，或点击选择", self.empty)
        t.setAlignment(Qt.AlignCenter)
        el.addWidget(t, 0, Qt.AlignHCenter)
        self.hint = caption(hint, wrap=True)
        self.hint.setAlignment(Qt.AlignCenter)
        if hint:
            el.addWidget(self.hint)
        el.addStretch(1)
        root.addWidget(self.empty)
        # 已选择
        self.filled = QWidget(self)
        fl = QHBoxLayout(self.filled)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(12)
        self.file_icon = IconWidget(FIF.FOLDER if mode == "dir" else FIF.DOCUMENT, self.filled)
        self.file_icon.setFixedSize(28, 28)
        fl.addWidget(self.file_icon, 0, Qt.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.name = ElidedStrongLabel("", mode=Qt.ElideMiddle)
        self.meta = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.meta.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        texts.addWidget(self.name)
        texts.addWidget(self.meta)
        fl.addLayout(texts, 1)
        self.change_btn = PushButton("更换")
        self.change_btn.clicked.connect(self.choose)
        fl.addWidget(self.change_btn, 0, Qt.AlignVCenter)
        root.addWidget(self.filled)
        self.filled.hide()
        DropFilter(self, self._dropped, self._accepts, self._set_drag)

    # ---- API
    def paths(self) -> list[str]:
        return list(self._paths)

    def path(self) -> str:
        return self._paths[0] if self._paths else ""

    def set_paths(self, paths: list[str], emit: bool = True) -> None:
        self._paths = list(paths)
        has = bool(paths)
        self.empty.setVisible(not has)
        self.filled.setVisible(has)
        self.setMinimumHeight(72 if has else 132)
        if has:
            first = paths[0]
            if len(paths) == 1:
                self.name.setText(os.path.basename(first.rstrip("\\/")) or first)
                folder = os.path.dirname(first)
                if os.path.isfile(first):
                    try:
                        self.meta.setText(f"{fmt_size(os.path.getsize(first))} · {folder}")
                    except OSError:
                        self.meta.setText(folder)
                else:
                    self.meta.setText(first)
            else:
                self.name.setText(f"已选择 {len(paths)} 个文件")
                self.meta.setText(os.path.dirname(first))
        self.update()
        if emit:
            self.picked.emit(list(paths))

    def choose(self) -> None:
        if self.mode == "dir":
            folder = QFileDialog.getExistingDirectory(self, "选择文件夹", self.path())
            paths = [os.path.normpath(folder)] if folder else []
        elif self.mode == "files":
            files, _ = QFileDialog.getOpenFileNames(self, "选择文件", "", self.file_filter)
            paths = [os.path.normpath(f) for f in files]
        else:
            f, _ = QFileDialog.getOpenFileName(self, "选择文件", os.path.dirname(self.path()), self.file_filter)
            paths = [os.path.normpath(f)] if f else []
        if paths:
            self.set_paths(paths)

    # ---- 拖放
    def _accepts(self, paths) -> bool:
        if self.mode == "dir":
            return len(paths) == 1 and os.path.isdir(paths[0])
        if self.mode == "file":
            return len(paths) == 1 and os.path.isfile(paths[0])
        return any(os.path.isfile(p) for p in paths)

    def _dropped(self, paths) -> None:
        if self.mode == "files":
            paths = [p for p in paths if os.path.isfile(p)]
        self.set_paths(paths)

    def _set_drag(self, on: bool) -> None:
        self._drag = on
        self.update()

    # ---- 交互
    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.choose()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.choose()
            return
        super().keyPressEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        accent = QColor(theme.accent())
        active = self._drag or (self._hover and not self._paths)
        if self._drag:
            fill = QColor(accent)
            fill.setAlpha(30 if isDarkTheme() else 18)
        elif self._paths:
            fill = QColor(theme.CARD_ALT)
        else:
            fill = QColor(255, 255, 255, 8) if isDarkTheme() else QColor(0, 0, 0, 5)
            if self._hover:
                fill = QColor(accent)
                fill.setAlpha(18 if isDarkTheme() else 10)
        pen = QPen(accent if (active or self.hasFocus()) else QColor(theme.BORDER_STRONG), 1.4)
        if not self._paths or self._drag:
            pen.setStyle(Qt.CustomDashLine)
            pen.setDashPattern([5, 4])
        else:
            pen = QPen(QColor(theme.BORDER), 1)
        p.setPen(pen)
        p.setBrush(fill)
        p.drawRoundedRect(r, 8, 8)
        p.end()


# ================================================================ 倒计时圆环
class CountdownRing(QWidget):
    """圆环进度 + 中心大号时间 + 小号说明。fraction ∈ [0,1] 为剩余比例。"""

    def __init__(self, color: str = "PRIMARY", size: int = 196, parent=None):
        super().__init__(parent)
        self._color = color
        self._fraction = 0.0
        self._main = "—"
        self._sub = "未开始"
        self._active = False
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def set_state(self, fraction: float, main: str, sub: str, active: bool = True) -> None:
        state = (max(0.0, min(1.0, fraction)), main, sub, active)
        if state != (self._fraction, self._main, self._sub, self._active):
            self._fraction, self._main, self._sub, self._active = state
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        stroke = max(8.0, self.width() * 0.055)
        r = QRectF(self.rect()).adjusted(stroke / 2 + 2, stroke / 2 + 2, -stroke / 2 - 2, -stroke / 2 - 2)
        pen = QPen(QColor(theme.TRACK), stroke, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(r)
        if self._active and self._fraction > 0:
            c = QColor(theme.accent()) if self._color == "PRIMARY" else QColor(theme.color(self._color))
            pen.setColor(c)
            p.setPen(pen)
            p.drawArc(r, 90 * 16, -int(360 * 16 * self._fraction))
        # 中心文字：大号等宽数字 + 小号说明
        main_font = num_font(self.width() * (0.19 if len(self._main) <= 5 else 0.15), QFont.Weight.DemiBold)
        fm = QFontMetrics(main_font)
        p.setFont(main_font)
        p.setPen(QColor(theme.TEXT if self._active else theme.TEXT_FAINT))
        main_rect = QRectF(0, self.height() / 2 - fm.height() * 0.72, self.width(), fm.height())
        p.drawText(main_rect, Qt.AlignCenter, self._main)
        p.setFont(ui_font(12))
        p.setPen(QColor(theme.TEXT_SUB))
        sub_rect = QRectF(stroke * 2, main_rect.bottom() + 2, self.width() - stroke * 4, 20)
        p.drawText(sub_rect, Qt.AlignHCenter | Qt.AlignTop,
                   QFontMetrics(ui_font(12)).elidedText(self._sub, Qt.ElideRight, int(sub_rect.width())))
        p.end()


# ================================================================ 选项胶囊
class ChipGroup(QWidget):
    """一组互斥的胶囊按钮（预设时长等）。``selected(value)``。"""

    selected = Signal(object)

    def __init__(self, items: list[tuple[str, object]], parent=None):
        super().__init__(parent)
        from qfluentwidgets import FlowLayout
        lay = FlowLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setHorizontalSpacing(8)
        lay.setVerticalSpacing(8)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict = {}
        for text, value in items:
            b = PillPushButton(text)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, v=value: self._on(v))
            self._group.addButton(b)
            lay.addWidget(b)
            self._buttons[value] = b
        self._value = None

    def _on(self, value) -> None:
        self._value = value
        self.selected.emit(value)

    def value(self):
        return self._value

    def set_value(self, value, emit: bool = False) -> None:
        b = self._buttons.get(value)
        if b is None:
            self._group.setExclusive(False)
            for btn in self._buttons.values():
                btn.setChecked(False)
            self._group.setExclusive(True)
            self._value = value
        else:
            b.setChecked(True)
            self._value = value
        if emit:
            self.selected.emit(value)

    def setEnabled(self, on: bool) -> None:  # noqa: N802
        for b in self._buttons.values():
            b.setEnabled(on)
        super().setEnabled(on)


# ================================================================ 状态占位
class StatePanel(QWidget):
    """空 / 加载 / 错误状态：图标 + 标题 + 说明 + 可选按钮。"""

    def __init__(self, parent=None, min_height: int = 220):
        super().__init__(parent)
        self.setMinimumHeight(min_height)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 24, 16, 24)
        lay.setSpacing(8)
        lay.addStretch(1)
        from qfluentwidgets import IconWidget
        self.icon = IconWidget(FIF.INFO, self)
        self.icon.setFixedSize(32, 32)
        lay.addWidget(self.icon, 0, Qt.AlignHCenter)
        self.ring = IndeterminateProgressRing(self, start=False)
        self.ring.setFixedSize(36, 36)
        self.ring.setStrokeWidth(3)
        self.ring.hide()
        lay.addWidget(self.ring, 0, Qt.AlignHCenter)
        lay.addSpacing(4)
        self.title = StrongBodyLabel("", self)
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title, 0, Qt.AlignHCenter)
        self.text = caption("")
        self.text.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.text)
        self.button = PushButton("", self)
        self.button.hide()
        lay.addSpacing(6)
        lay.addWidget(self.button, 0, Qt.AlignHCenter)
        lay.addStretch(1)
        self._action = None
        self.button.clicked.connect(lambda: self._action and self._action())

    def show_state(self, icon, title: str, text: str = "", action_text: str = "",
                   action=None, loading: bool = False) -> None:
        self.ring.setVisible(loading)
        if loading and self.isVisible():
            self.ring.start()
        else:
            self.ring.stop()
        self.icon.setVisible(not loading and icon is not None)
        if icon is not None:
            self.icon.setIcon(icon)
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self._action = action
        self.button.setText(action_text)
        self.button.setVisible(bool(action_text))

    def showEvent(self, event):
        super().showEvent(event)
        if not self.ring.isHidden():
            self.ring.start()

    def hideEvent(self, event):
        self.ring.stop()
        super().hideEvent(event)


# ================================================================ 复制行
class CopyRow(QWidget):
    """「标签   等宽数值   复制」一行，数值过长时中间省略 + 提示。"""

    def __init__(self, label: str, what: str = "", parent=None):
        super().__init__(parent)
        self._what = what or label
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lab = CaptionLabel(label)
        lab.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        lab.setFixedWidth(44)
        lay.addWidget(lab)
        self.value = ElidedBodyLabel("—", mode=Qt.ElideMiddle)
        self.value.setFont(num_font(14, QFont.Weight.DemiBold))
        lay.addWidget(self.value, 1)
        self.copy_btn = TransparentToolButton(FIF.COPY)
        self.copy_btn.setFixedSize(30, 30)
        tip(self.copy_btn, f"复制 {self._what}")
        self.copy_btn.clicked.connect(lambda: copy_text(self, self.value.fullText(), self._what))
        lay.addWidget(self.copy_btn)

    def set_value(self, text: str) -> None:
        self.value.setText(text or "—")
        self.copy_btn.setEnabled(bool(text))


# ================================================================ 状态胶囊（可读 text()）
class StatusBadge(QWidget):
    """任务状态胶囊：圆点（忙碌时为转圈）+ 省略文本，悬停看全文。

    ``kind``：info / busy / ok / error / warn。保留 ``text()`` / ``setText()``，
    可直接替换原来的状态标签；文本为空时自动隐藏。
    """

    _TONES = {
        "info": ("TEXT_SUB", "TRACK"),
        "busy": ("PRIMARY", "PRIMARY_SOFT"),
        "ok": ("GREEN", "GREEN_SOFT"),
        "warn": ("AMBER", "AMBER_SOFT"),
        "error": ("RED", "RED_SOFT"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        self._text = ""
        self._kind = "info"
        self._angle = 0
        self._font = ui_font(12)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._spin)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setAccessibleName("状态")
        qconfig.themeChanged.connect(self.update)
        self.hide()

    # ---- 与标签兼容的接口
    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802
        self.set_state(text, self._kind)

    def kind(self) -> str:
        return self._kind

    def set_state(self, text: str, kind: str = "info") -> None:
        if (text, kind) == (self._text, self._kind):
            return
        self._text, self._kind = text, kind
        self.setAccessibleDescription(text)
        self.updateGeometry()
        self.setVisible(bool(text))
        self._sync_timer()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(QFontMetrics(self._font).horizontalAdvance(self._text) + 44, 26)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(min(self.sizeHint().width(), 72), 26)

    def _sync_timer(self) -> None:
        if self._kind == "busy" and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()

    def _spin(self) -> None:
        self._angle = (self._angle + 24) % 360
        self.update()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._sync_timer()

    def hideEvent(self, e) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802
        fg_key, bg_key = self._TONES.get(self._kind, self._TONES["info"])
        fg = QColor(theme.accent() if fg_key == "PRIMARY" else theme.color(fg_key))
        bg = QColor(theme.color(bg_key))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        cx, cy = 14.0, r.center().y()
        if self._kind == "busy":
            p.setPen(QPen(fg, 1.6, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(cx - 5, cy - 5, 10, 10), -self._angle * 16, 270 * 16)
        else:
            p.setBrush(fg)
            p.drawEllipse(QPointF(cx, cy), 3.2, 3.2)
        p.setFont(self._font)
        p.setPen(QColor(theme.TEXT) if self._kind == "info" else fg)
        fm = QFontMetrics(self._font)
        avail = int(r.width()) - 24 - 10
        shown = fm.elidedText(self._text, Qt.ElideRight, max(0, avail))
        self.setToolTip(self._text if shown != self._text else "")
        p.drawText(QRectF(24, 0, avail + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, shown)
        p.end()


# ================================================================ 信息行
class InfoLine(QWidget):
    """小图标 + 说明文字（隐私提示等），比裸露的说明文字更易识别。"""

    def __init__(self, text: str, icon=None, parent=None):
        super().__init__(parent)
        from qfluentwidgets import IconWidget
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 0, 0)
        lay.setSpacing(8)
        self.icon = IconWidget(icon or FIF.INFO, self)
        self.icon.setFixedSize(14, 14)
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        self.label = caption(text)
        lay.addWidget(self.label, 1)
        # 第一行文字与图标居中对齐
        lay.setAlignment(self.icon, Qt.AlignTop)
        self.icon.setContentsMargins(0, 0, 0, 0)

    def setText(self, text: str) -> None:  # noqa: N802
        self.label.setText(text)


# ================================================================ 工具栏
class ToolBar(QWidget):
    """一条有底色的工具栏：``left`` 与 ``right`` 两组；宽度不足时自动分成两行。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.box = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.box.setContentsMargins(10, 8, 10, 8)
        self.box.setSpacing(8)
        self.left = QHBoxLayout()
        self.left.setSpacing(6)
        self.right = QHBoxLayout()
        self.right.setSpacing(6)
        self.box.addLayout(self.left)
        self.box.addStretch(1)
        self.box.addLayout(self.right)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        qconfig.themeChanged.connect(self.update)

    def add_divider(self, layout: QHBoxLayout) -> None:
        layout.addWidget(_VDivider(self))

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.reflow()

    def reflow(self) -> None:
        need = self.left.minimumSize().width() + self.right.minimumSize().width() + 40
        direction = QBoxLayout.TopToBottom if self.width() < need else QBoxLayout.LeftToRight
        if self.box.direction() != direction:
            self.box.setDirection(direction)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(r, 8, 8)
        p.end()


class _VDivider(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(9, 22)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
        p.drawLine(4, 2, 4, self.height() - 2)
        p.end()


# ================================================================ 填充图标
def draw_star(p: QPainter, center: QPointF, radius: float, color: QColor, filled: bool = True) -> None:
    """五角星（收藏标记）。filled=False 时只描边。"""
    import math
    from PySide6.QtGui import QPolygonF
    pts = []
    for i in range(10):
        r = radius if i % 2 == 0 else radius * 0.45
        a = math.radians(-90 + i * 36)
        pts.append(QPointF(center.x() + r * math.cos(a), center.y() + r * math.sin(a)))
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if filled:
        p.setPen(QPen(color, 1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(color)
    else:
        p.setPen(QPen(color, 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
    p.drawPolygon(QPolygonF(pts))
    p.restore()
