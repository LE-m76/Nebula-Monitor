"""按用户选择记录纯文本和图片，仅保存在本次运行的内存中。"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QColor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QHBoxLayout, QListWidgetItem, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    CheckBox, FluentIcon as FIF, IconWidget, ListWidget, MessageBoxBase, PlainTextEdit,
    PrimaryPushButton, PushButton, SearchLineEdit, SegmentedWidget, SubtitleLabel, SwitchButton,
    TransparentToolButton, isDarkTheme, qconfig,
)
from qfluentwidgets.components.widgets.list_view import ListItemDelegate

from ui import theme
from ui.common import Card
from ui.tools.base import StarButton, StatePanel, ToolBar, ToolView, caption, draw_star, fmt_size, tip
from ui.widgets.components import ElidedCaptionLabel, ui_font

_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


@dataclass
class Clip:
    key: bytes
    value: str | QImage
    size: int
    time: str
    favorite: bool = False
    stamp: float = 0.0

    @property
    def image(self):
        return isinstance(self.value, QImage)

    @property
    def kind(self):
        if self.image:
            return "image"
        return "link" if _URL.fullmatch(self.value.strip()) else "text"

    @property
    def summary(self):
        if self.image:
            return f"图片  {self.value.width()} × {self.value.height()}"
        return " ".join(self.value[:160].split())


def relative_time(stamp: float, fallback: str = "") -> str:
    if not stamp:
        return fallback
    delta = max(0, int(time.time() - stamp))
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{delta // 60} 分钟前"
    if delta < 86400:
        return f"{delta // 3600} 小时前"
    return fallback or datetime.fromtimestamp(stamp).strftime("%m-%d %H:%M")


KIND_META = {           # 类型 → (名称, 图标, 主题色令牌)
    "text": ("文字", FIF.FONT, "CHART_CPU"),
    "link": ("链接", FIF.LINK, "CHART_GPU"),
    "image": ("图片", FIF.PHOTO, "CHART_MEM"),
}


class ClipboardHistory(QObject):
    changed = Signal()
    notice = Signal(str)
    MAX_ITEMS = 50
    MAX_BYTES = 48 * 1024**2

    def __init__(self, parent):
        super().__init__(parent)
        self.enabled = False
        self.entries: list[Clip] = []
        self._writing = False
        self._clipboard = QApplication.clipboard()

    def enable(self, enabled):
        if enabled == self.enabled:
            return
        self.enabled = enabled
        if enabled:
            self._clipboard.dataChanged.connect(self.collect)
        else:
            self._clipboard.dataChanged.disconnect(self.collect)
        self.changed.emit()

    def collect(self, manual=False):
        if self._writing or not (self.enabled or manual):
            return
        mime = self._clipboard.mimeData()
        if mime is None:
            self.notice.emit("剪贴板为空")
            return
        for fmt in mime.formats():
            name = fmt.lower()
            if ("excludeclipboardcontentfrommonitorprocessing" in name or
                    "x-kde-passwordmanagerhint" in name or
                    ("canincludeinclipboardhistory" in name and
                     not int.from_bytes(bytes(mime.data(fmt)), "little"))):
                self.notice.emit("已跳过标记为不记录的内容")
                return
        if mime.hasImage():
            image = self._clipboard.image()
            if image.isNull() or image.sizeInBytes() > self.MAX_BYTES:
                self.notice.emit("图片无法读取或超过 48 MB")
                return
            # 保留原图，不读取本地文件，也不生成磁盘缩略图。
            digest = sha256(f"{image.size()}:{image.format()}".encode())
            digest.update(image.constBits())
            self.add(Clip(digest.digest(), QImage(image), image.sizeInBytes(), ""))
        elif mime.hasText() and not (mime.hasUrls() and any(url.isLocalFile() for url in mime.urls())):
            text = mime.text()
            if not text.strip():
                self.notice.emit("没有可记录的文字")
                return
            if len(text) > 100_000:
                self.notice.emit("已跳过超过 10 万字的文本")
                return
            self.add(Clip(sha256(text.encode("utf-8", "replace")).digest(), text, len(text) * 4, ""))
        elif manual:
            self.notice.emit("请先复制文字或图片")

    def add(self, entry):
        remaining = []
        for old in self.entries:
            if old.key == entry.key:
                entry.favorite = old.favorite
            else:
                remaining.append(old)
        total = sum(c.size for c in remaining) + entry.size
        while len(remaining) >= self.MAX_ITEMS or total > self.MAX_BYTES:
            victim = next((i for i in reversed(range(len(remaining))) if not remaining[i].favorite), None)
            if victim is None:
                self.notice.emit("收藏已占满空间，请先移除部分收藏")
                return
            total -= remaining.pop(victim).size
        entry.time = datetime.now().strftime("%H:%M:%S")
        entry.stamp = time.time()
        self.entries = [entry, *remaining]
        self.changed.emit()

    def copy(self, entry):
        self._writing = True
        try:
            if entry.image:
                self._clipboard.setImage(entry.value)
            else:
                self._clipboard.setText(entry.value)
        finally:
            self._writing = False
        self.notice.emit("已复制到系统剪贴板")

    def clear(self, keep_favorites=False):
        self.entries = [c for c in self.entries if keep_favorites and c.favorite]
        self.changed.emit()


# ================================================================ 部件
class FilterSegments(SegmentedWidget):
    """分段筛选；保留 ComboBox 风格的 currentIndex / setCurrentIndex / currentIndexChanged。"""

    currentIndexChanged = Signal(int)

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        self._index = 0
        for i, label in enumerate(labels):
            self.addItem(str(i), label, onClick=lambda _=False, i=i: self.setCurrentIndex(i))
        self.setCurrentItem("0")

    def currentIndex(self) -> int:  # noqa: N802
        return self._index

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if str(index) not in self.items:
            return
        if self.currentRouteKey() != str(index):
            self.setCurrentItem(str(index))
        if index != self._index:
            self._index = index
            self.currentIndexChanged.emit(index)


class ImagePreview(QWidget):
    """按可用空间等比缩放的图片预览，带细边框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: QImage | None = None
        self._cache: QPixmap | None = None
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        qconfig.themeChanged.connect(self.update)

    def set_image(self, image):
        self._image = image
        self._cache = None
        self.update()

    def clear(self):
        self.set_image(None)

    def resizeEvent(self, e):
        self._cache = None
        super().resizeEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(theme.CARD_ALT))
        p.drawRoundedRect(r, 8, 8)
        if self._image is not None and not self._image.isNull():
            area = r.adjusted(14, 14, -14, -14).toRect().size()
            if area.width() > 8 and area.height() > 8:
                if self._cache is None:
                    img = self._image
                    if img.width() > area.width() or img.height() > area.height():
                        img = img.scaled(area, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    self._cache = QPixmap.fromImage(img)
                pix = self._cache
                x, y = r.center().x() - pix.width() / 2, r.center().y() - pix.height() / 2
                p.drawPixmap(QPointF(x, y), pix)
                p.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(x - 0.5, y - 0.5, pix.width() + 1, pix.height() + 1))
        p.end()


class ClipDelegate(ListItemDelegate):
    """记录行：类型徽章 / 缩略图 + 单行预览 + 右侧相对时间与收藏星；悬停显示复制、收藏、删除。"""

    ROW = 52
    ACTIONS = ("copy", "favorite", "delete")

    def __init__(self, view: "ClipboardView", parent):
        super().__init__(parent)
        self.view = view
        self.mouse = QPointF(-1, -1)

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), self.ROW)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.text = ""
        option.icon = QIcon()

    @staticmethod
    def action_rects(rect) -> dict:
        size, gap = 28, 2
        right = rect.right() - 8
        cy = rect.center().y()
        out = {}
        for name in reversed(ClipDelegate.ACTIONS):
            out[name] = QRectF(right - size, cy - size / 2 + 0.5, size, size)
            right -= size + gap
        return out

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        row = index.row()
        entries = self.view.visible_entries
        if not 0 <= row < len(entries):
            return
        entry = entries[row]
        p = painter
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(option.rect)
        cy = r.center().y()
        hover = self.hoverRow == row
        kind = entry.kind
        name, icon, token = KIND_META[kind]

        # 徽章 / 缩略图
        badge = QRectF(r.left() + 14, cy - 16, 32, 32)
        if kind == "image":
            path = QPainterPath()
            path.addRoundedRect(badge, 6, 6)
            p.fillPath(path, QColor(theme.TRACK))
            pix = self.view.thumbnail(entry)
            p.save()
            p.setClipPath(path)
            size = pix.deviceIndependentSize()
            p.drawPixmap(QPointF(badge.center().x() - size.width() / 2, badge.center().y() - size.height() / 2), pix)
            p.restore()
            p.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        else:
            tint = QColor(theme.color(token))
            bg = QColor(tint)
            bg.setAlpha(52 if isDarkTheme() else 28)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(badge, 8, 8)
            icon.render(p, badge.adjusted(8, 8, -8, -8), fill=tint.name())

        # 右侧：悬停时操作按钮，否则时间 + 收藏星
        actions = self.action_rects(r)
        if hover:
            right_edge = min(a.left() for a in actions.values()) - 8
            for key, rect in actions.items():
                if rect.contains(self.mouse):
                    hl = QColor(255, 255, 255, 22) if isDarkTheme() else QColor(0, 0, 0, 14)
                    p.setPen(Qt.NoPen)
                    p.setBrush(hl)
                    p.drawRoundedRect(rect, 5, 5)
                c = QColor(theme.TEXT_SUB)
                if key == "favorite":
                    draw_star(p, rect.center(), 7, QColor(theme.AMBER) if entry.favorite else c, entry.favorite)
                elif key == "copy":
                    FIF.COPY.render(p, rect.adjusted(7, 7, -7, -7), fill=c.name())
                else:
                    FIF.DELETE.render(p, rect.adjusted(7, 7, -7, -7), fill=c.name())
        else:
            x = r.right() - 14
            if entry.favorite:
                draw_star(p, QPointF(x - 7, cy), 7, QColor(theme.AMBER), True)
                x -= 14 + 10
            p.setFont(ui_font(12))
            p.setPen(QColor(theme.TEXT_FAINT))
            when = relative_time(entry.stamp, entry.time)
            w = QFontMetrics(p.font()).horizontalAdvance(when)
            p.drawText(QRectF(x - w, r.top(), w, r.height()), Qt.AlignVCenter | Qt.AlignRight, when)
            right_edge = x - w - 14

        # 主文字
        left = badge.right() + 12
        avail = max(0, int(right_edge - left))
        main_font = ui_font(13)
        p.setFont(main_font)
        fm = QFontMetrics(main_font)
        if kind == "image":
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(left, r.top(), avail, r.height()), Qt.AlignVCenter | Qt.AlignLeft, name)
            nw = fm.horizontalAdvance(name) + 10
            meta = f"{entry.value.width()} × {entry.value.height()}"
            p.setFont(ui_font(12))
            p.setPen(QColor(theme.TEXT_SUB))
            p.drawText(QRectF(left + nw, r.top(), max(0, avail - nw), r.height()),
                       Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(p.font()).elidedText(meta, Qt.ElideRight, max(0, avail - nw)))
        else:
            p.setPen(QColor(theme.accent() if kind == "link" else theme.TEXT))
            text = entry.summary
            p.drawText(QRectF(left, r.top(), avail, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(text, Qt.ElideRight, avail))
        p.restore()


# ================================================================ 视图
class ClipboardView(ToolView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        owner = hub.window()
        if getattr(owner, "clipboard_history", None) is None:
            owner.clipboard_history = ClipboardHistory(owner)
        self.history = hub.clipboard_history = owner.clipboard_history
        self.current = None
        self.visible_entries = []
        self._thumbs: dict[int, QPixmap] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        # ---- 顶部信息条：开关 + 说明 + 操作
        self.bar = ToolBar(self)
        self.top = self.bar.box
        self.record = SwitchButton()
        self.record.setOnText("正在记录")
        self.record.setOffText("自动记录")
        self.record.setChecked(self.history.enabled)
        self.record.checkedChanged.connect(self._enable)
        self.bar.left.addWidget(self.record)
        self.bar.add_divider(self.bar.left)
        info_icon = IconWidget(FIF.INFO)
        info_icon.setFixedSize(14, 14)
        self.bar.left.addWidget(info_icon)
        note = "开启后会记录新复制的文字和图片，可能包含敏感信息。最多保留 50 条、共 48 MB，退出程序后连同收藏一起清空。"
        self.note = ElidedCaptionLabel("仅存于内存 · 最多 50 条 / 48 MB · 退出后清空（含收藏）")
        self.note.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        self.note.setToolTip(note)
        self.note.setMinimumWidth(60)
        self.bar.left.addWidget(self.note, 1)
        self.capture = PushButton(FIF.PASTE, "记录当前内容")
        self.capture.clicked.connect(lambda: self.history.collect(manual=True))
        self.clear_btn = PushButton(FIF.BROOM, "清理记录")
        self.clear_btn.clicked.connect(self._clear)
        self.bar.right.addWidget(self.capture)
        self.bar.right.addWidget(self.clear_btn)
        root.addWidget(self.bar)
        # 说明文字优先占用剩余宽度，而不是留白
        self.bar.box.setStretch(0, 1)
        self.bar.box.setStretch(1, 0)

        self.panes = QBoxLayout(QBoxLayout.LeftToRight)
        self.panes.setSpacing(16)
        root.addLayout(self.panes)

        # ---- 历史列表
        self.history_card = Card("历史记录")
        self.filters = FilterSegments(["全部", "文字", "图片", "收藏"])
        self.filters.currentIndexChanged.connect(self._render)
        self.history_card.head_right.addWidget(self.filters)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("搜索文字  Ctrl+F")
        QShortcut(QKeySequence.Find, self, self._find, context=Qt.WidgetWithChildrenShortcut)
        self.search.textChanged.connect(self._render)
        self.history_card.body.addWidget(self.search)
        self.list_stack = QStackedWidget()
        self.list = ListWidget()
        self.delegate = ClipDelegate(self, self.list)
        self.list.setItemDelegate(self.delegate)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._select)
        self.list.itemActivated.connect(self._copy)
        QShortcut(QKeySequence.Copy, self.list, self._copy, context=Qt.WidgetShortcut)
        QShortcut(QKeySequence("Ctrl+D"), self.list, self._favorite, context=Qt.WidgetShortcut)
        QShortcut(QKeySequence.Delete, self.list, self._remove, context=Qt.WidgetShortcut)
        self.list.viewport().installEventFilter(self)
        self.empty = StatePanel(min_height=200)
        self.list_stack.addWidget(self.list)
        self.list_stack.addWidget(self.empty)
        self.list_stack.setMinimumHeight(260)
        self.history_card.body.addWidget(self.list_stack, 1)
        self.status = caption(wrap=False)
        self.history_card.body.addWidget(self.status)
        self.panes.addWidget(self.history_card, 5)

        # ---- 预览
        self.detail = Card("预览")
        self.favorite = tip(StarButton(), "收藏或取消收藏")
        self.favorite.setAccessibleName("收藏或取消收藏")
        self.favorite.clicked.connect(self._favorite)
        self.remove_btn = tip(TransparentToolButton(FIF.DELETE), "删除这条记录")
        self.remove_btn.setAccessibleName("删除这条记录")
        self.remove_btn.clicked.connect(self._remove)
        self.detail.head_right.addWidget(self.favorite)
        self.detail.head_right.addWidget(self.remove_btn)
        self.preview = QStackedWidget()
        self.text = PlainTextEdit()
        self.text.setReadOnly(True)
        self.picture = ImagePreview()
        self.preview.addWidget(self.text)
        self.preview.addWidget(self.picture)
        self.preview.setMinimumHeight(260)
        self.detail.body.addWidget(self.preview, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.meta = ElidedCaptionLabel("")
        self.meta.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        buttons.addWidget(self.meta, 1)
        self.send = PushButton(FIF.LANGUAGE, "去翻译")
        self.send.clicked.connect(self._send)
        self.copy_btn = PrimaryPushButton(FIF.COPY, "复制")
        self.copy_btn.clicked.connect(self._copy)
        buttons.addWidget(self.send)
        buttons.addWidget(self.copy_btn)
        self.detail.body.addLayout(buttons)
        self.panes.addWidget(self.detail, 6)

        self._clock = QTimer(self)
        self._clock.setInterval(30_000)
        self._clock.timeout.connect(self._tick)
        self.history.changed.connect(self._changed)
        self.history.notice.connect(self.status.setText)
        qconfig.themeChanged.connect(self._changed)
        self._render()

    # ------------------------------------------------------------ 生命周期
    def _enable(self, enabled):
        self.history.enable(enabled)
        self.hub._update_chips()

    def showEvent(self, event):
        super().showEvent(event)
        self._clock.start()
        self._render()

    def hideEvent(self, event):
        # 最小化也释放预览，避免淘汰的条目继续被隐藏列表引用。
        self._clock.stop()
        self.current = None
        self.visible_entries = []
        self._thumbs.clear()
        self.text.clear()
        self.picture.clear()
        self.list.clear()
        super().hideEvent(event)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.panes.setDirection(QBoxLayout.TopToBottom if self.width() < 720 else QBoxLayout.LeftToRight)
        # 列表与预览尽量填满可视区域
        if self.width() >= 720:
            room = self.hub.viewport().height() - self.y() - 28 - self.bar.sizeHint().height() - 16 - 190
            self.list_stack.setMinimumHeight(max(260, min(640, room)))
            self.preview.setMinimumHeight(max(260, min(640, room + 40)))
        else:
            self.list_stack.setMinimumHeight(260)
            self.preview.setMinimumHeight(240)

    def _tick(self):
        if self.isVisible():
            self.list.viewport().update()
            self._update_meta()

    def _changed(self, *_):
        if self.isVisible():
            self._render()

    # ------------------------------------------------------------ 列表
    def thumbnail(self, entry) -> QPixmap:
        pix = self._thumbs.get(id(entry))
        if pix is None:
            # 先在原图上截取中心正方形，避免长截图缩放成超长位图。
            image = entry.value
            side = min(image.width(), image.height())
            square = image.copy((image.width()-side)//2, (image.height()-side)//2, side, side) if max(image.width(), image.height()) > side * 2 else image
            pix = QPixmap.fromImage(square.scaled(64, 64, Qt.KeepAspectRatioByExpanding,
                                                       Qt.SmoothTransformation))
            pix.setDevicePixelRatio(2)
            self._thumbs[id(entry)] = pix
        return pix

    def eventFilter(self, obj, event):
        if obj is self.list.viewport():
            t = event.type()
            if t == QEvent.MouseMove:
                self.delegate.mouse = event.position()
                obj.update()
            elif t == QEvent.Leave:
                self.delegate.mouse = QPointF(-1, -1)
            elif t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease) \
                    and event.button() == Qt.LeftButton:
                hit = self._hit(event.position())
                if hit is not None:
                    if t == QEvent.MouseButtonRelease:
                        self._row_action(*hit)
                    return True
        return super().eventFilter(obj, event)

    def _hit(self, pos):
        index = self.list.indexAt(pos.toPoint())
        if not index.isValid():
            return None
        for name, rect in ClipDelegate.action_rects(QRectF(self.list.visualRect(index))).items():
            if rect.contains(pos):
                return index.row(), name
        return None

    def _row_action(self, row, name):
        if not 0 <= row < len(self.visible_entries):
            return
        entry = self.visible_entries[row]
        if name == "copy":
            self.history.copy(entry)
        elif name == "favorite":
            self._toggle_favorite(entry)
        else:
            self.history.entries.remove(entry)
            self.history.changed.emit()
            self.status.setText("已删除 1 条记录")

    def _render(self, *_):
        terms = self.search.text().casefold().split()
        mode = self.filters.currentIndex()
        rows = [entry for entry in self.history.entries
                if (mode == 0 or (mode == 1 and not entry.image) or
                    (mode == 2 and entry.image) or (mode == 3 and entry.favorite))
                and (not terms or all(term in (entry.summary if entry.image else entry.value.casefold())
                                      for term in terms))]
        keep = self.current if self.current in rows else None
        self.visible_entries = rows
        live = {id(e) for e in self.history.entries}
        self._thumbs = {k: v for k, v in self._thumbs.items() if k in live}
        total = len(self.history.entries)
        used = sum(entry.size for entry in self.history.entries)
        self.history_card.set_hint(f"{len(rows)} / {total} 条 · {used / 1048576:.1f} MB" if total else "")
        self.clear_btn.setEnabled(bool(self.history.entries))
        self.list.blockSignals(True)
        self.list.clear()
        for entry in rows:
            item = QListWidgetItem(entry.summary)
            item.setToolTip(entry.summary if not entry.image else "")
            item.setSizeHint(QSize(0, ClipDelegate.ROW))
            self.list.addItem(item)
        if rows:
            self.list.setCurrentRow(rows.index(keep) if keep is not None else 0)
        self.list.blockSignals(False)
        self.list.updateSelectedRows()
        self._select(self.list.currentRow())
        if rows:
            self.list_stack.setCurrentWidget(self.list)
            self.status.setText("回车复制 · Ctrl+D 收藏 · Delete 删除")
        elif total:
            self.empty.show_state(FIF.SEARCH, "没有匹配的记录", "换个关键词，或切换到「全部」查看所有记录。",
                                  "清除筛选", self._reset_filters)
            self.list_stack.setCurrentWidget(self.empty)
            self.status.setText("")
        else:
            hint = ("复制文字或图片后会自动出现在这里。" if self.history.enabled
                    else "打开「自动记录」后复制的内容会出现在这里，也可以点击「记录当前内容」。")
            self.empty.show_state(FIF.PASTE, "还没有剪贴板记录", hint)
            self.list_stack.setCurrentWidget(self.empty)
            self.status.setText("")

    def _find(self):
        self.search.setFocus()
        self.search.selectAll()

    def _reset_filters(self):
        self.search.clear()
        self.filters.setCurrentIndex(0)

    def _select(self, index):
        entry = self.visible_entries[index] if 0 <= index < len(self.visible_entries) else None
        self.current = entry
        for button in (self.copy_btn, self.send, self.favorite, self.remove_btn):
            button.setEnabled(entry is not None)
        image = bool(entry and entry.image)
        self.favorite.set_on(bool(entry and entry.favorite))
        self.favorite.setToolTip("取消收藏" if entry and entry.favorite else "收藏")
        self.send.setText("提取文字" if image else "去翻译")
        self.send.setIcon(FIF.CLIPPING_TOOL if image else FIF.LANGUAGE)
        self.text.setPlainText(entry.value if entry and not image else "")
        self.text.setPlaceholderText("选择一条记录查看内容" if self.history.entries
                                     else "点击「记录当前内容」，或开启自动记录后再复制")
        self.picture.set_image(entry.value if image else None)
        self.preview.setCurrentWidget(self.picture if image else self.text)
        self._update_meta()

    def _update_meta(self):
        entry = self.current
        if entry is None:
            self.detail.set_hint("")
            self.meta.setText("")
            return
        name = KIND_META[entry.kind][0]
        when = relative_time(entry.stamp, entry.time)
        if entry.image:
            parts = [name, f"{entry.value.width()} × {entry.value.height()}", fmt_size(entry.size)]
        else:
            parts = [name, f"{len(entry.value):,} 字"]
        self.meta.setText(" · ".join(parts))
        self.detail.set_hint(f"{when} · {entry.time}" if when != entry.time else entry.time)

    def _preview_image(self):
        # 兼容旧接口：图片预览改为自绘，缩放在绘制时完成。
        self.picture.update()

    # ------------------------------------------------------------ 操作
    def _remove(self):
        if self.current is not None:
            self._row_action(self.list.currentRow(), "remove")

    def _toggle_favorite(self, entry):
        entry.favorite = not entry.favorite
        self.history.changed.emit()
        if entry is self.current and entry in self.visible_entries:
            self.list.setCurrentRow(self.visible_entries.index(entry))
        self.status.setText("已收藏，本次运行中保留" if entry.favorite else "已取消收藏")

    def _favorite(self):
        if self.current is not None:
            self._toggle_favorite(self.current)

    def _clear(self):
        favorites = any(c.favorite for c in self.history.entries)
        dialog = MessageBoxBase(self.window())
        dialog.widget.setMinimumWidth(360)
        dialog.viewLayout.addWidget(SubtitleLabel("清理剪贴板记录"))
        dialog.viewLayout.addWidget(caption("仅删除本程序的记录，系统剪贴板保持不变。"))
        keep = CheckBox("保留收藏", dialog.widget)
        keep.setChecked(True)
        if favorites:
            dialog.viewLayout.addWidget(keep)
        else:
            keep.hide()
        dialog.yesButton.setText("清理")
        dialog.cancelButton.setText("取消")
        if dialog.exec():
            self.history.clear(keep.isChecked())
        dialog.deleteLater()

    def _copy(self, *_):
        if self.current:
            self.history.copy(self.current)

    def _send(self):
        entry = self.current
        if entry is None:
            return
        key = "ocr" if entry.image else "translate"
        panel = self.hub.panels.get(key)
        if panel and panel.busy():
            self.status.setText("目标工具正在处理，请稍后重试")
            return
        self.hub.open_tool(key)
        panel = self.hub.current_panel
        if entry.image:
            panel.recognize_image(entry.value)
        else:
            panel.import_text(entry.value)
