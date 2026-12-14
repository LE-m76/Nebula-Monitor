"""按用户选择记录纯文本和图片，仅保存在本次运行的内存中。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from PySide6.QtCore import QObject, Qt, Signal, QSize
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QHBoxLayout, QLabel, QListWidgetItem, QSizePolicy, QStackedWidget, QVBoxLayout,
)
from qfluentwidgets import (
    CheckBox, ComboBox, FluentIcon as FIF, ListWidget, MessageBoxBase, PlainTextEdit,
    PrimaryPushButton, SubtitleLabel,
    PushButton, SearchLineEdit, SwitchButton, TransparentToolButton, qconfig,
)

from ui.common import Card
from ui.tools.base import ToolView, caption, tip


@dataclass
class Clip:
    key: bytes
    value: str | QImage
    size: int
    time: str
    favorite: bool = False

    @property
    def image(self):
        return isinstance(self.value, QImage)

    @property
    def summary(self):
        if self.image:
            return f"图片  {self.value.width()} × {self.value.height()}"
        return " ".join(self.value[:160].split())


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


class ClipboardView(ToolView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        owner = hub.window()
        if getattr(owner, "clipboard_history", None) is None:
            owner.clipboard_history = ClipboardHistory(owner)
        self.history = hub.clipboard_history = owner.clipboard_history
        self.current = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)
        top = QBoxLayout(QBoxLayout.LeftToRight)
        self.top = top
        self.record = SwitchButton()
        self.record.setOnText("正在记录")
        self.record.setOffText("自动记录")
        self.record.setChecked(self.history.enabled)
        self.record.checkedChanged.connect(self._enable)
        self.capture = PushButton(FIF.PASTE, "记录当前内容")
        self.capture.clicked.connect(lambda: self.history.collect(manual=True))
        self.clear_btn = PushButton(FIF.BROOM, "清理记录")
        self.clear_btn.clicked.connect(self._clear)
        top.addWidget(self.record)
        top.addStretch()
        top.addWidget(self.capture)
        top.addWidget(self.clear_btn)
        root.addLayout(top)
        root.addWidget(caption("开启后会记录新复制的文字和图片，可能包含敏感信息。最多保留 50 条、共 48 MB，退出程序后连同收藏一起清空。"))

        self.panes = QBoxLayout(QBoxLayout.LeftToRight)
        self.panes.setSpacing(14)
        root.addLayout(self.panes)
        self.history_card = Card("历史记录")
        self.filters = ComboBox()
        self.filters.addItems(["全部", "文字", "图片", "收藏"])
        self.filters.currentIndexChanged.connect(self._render)
        self.history_card.head_right.addWidget(self.filters)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("搜索文字")
        self.search.textChanged.connect(self._render)
        self.history_card.body.addWidget(self.search)
        self.list = ListWidget()
        self.list.setMinimumHeight(210)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.currentRowChanged.connect(self._select)
        self.list.itemDoubleClicked.connect(self._copy)
        self.history_card.body.addWidget(self.list, 1)
        self.panes.addWidget(self.history_card, 5)

        self.detail = Card("预览")
        self.favorite = tip(TransparentToolButton(FIF.HEART), "收藏或取消收藏")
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
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.preview.addWidget(self.text)
        self.preview.addWidget(self.picture)
        self.preview.setMinimumHeight(210)
        self.detail.body.addWidget(self.preview, 1)
        buttons = QHBoxLayout()
        self.send = PushButton(FIF.LANGUAGE, "去翻译")
        self.send.clicked.connect(self._send)
        self.copy_btn = PrimaryPushButton(FIF.COPY, "复制")
        self.copy_btn.clicked.connect(self._copy)
        buttons.addStretch()
        buttons.addWidget(self.send)
        buttons.addWidget(self.copy_btn)
        self.detail.body.addLayout(buttons)
        self.panes.addWidget(self.detail, 6)
        self.status = caption()
        root.addWidget(self.status)
        self.visible_entries = []
        self.history.changed.connect(self._changed)
        self.history.notice.connect(self.status.setText)
        qconfig.themeChanged.connect(self._changed)
        self._render()

    def _enable(self, enabled):
        self.history.enable(enabled)
        self.hub._update_chips()

    def showEvent(self, event):
        super().showEvent(event)
        self._render()

    def hideEvent(self, event):
        # 最小化也释放预览，避免淘汰的条目继续被隐藏列表引用。
        self.current = None
        self.visible_entries = []
        self.text.clear()
        self.picture.clear()
        self.list.clear()
        super().hideEvent(event)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.panes.setDirection(QBoxLayout.TopToBottom if self.width() < 680 else QBoxLayout.LeftToRight)
        self.top.setDirection(QBoxLayout.TopToBottom if self.width() < 480 else QBoxLayout.LeftToRight)
        self._preview_image()

    def _changed(self, *_):
        if self.isVisible():
            self._render()

    def _render(self, *_):
        term = self.search.text().strip().casefold()
        mode = self.filters.currentIndex()
        rows = [entry for entry in self.history.entries
                if (mode == 0 or (mode == 1 and not entry.image) or
                    (mode == 2 and entry.image) or (mode == 3 and entry.favorite))
                and (not term or (not entry.image and term in entry.value.casefold()))]
        self.visible_entries = rows
        self.history_card.set_hint(f"{len(rows)} / {len(self.history.entries)} 条")
        self.clear_btn.setEnabled(bool(self.history.entries))
        self.list.blockSignals(True)
        self.list.clear()
        for entry in rows:
            item = QListWidgetItem(("★  " if entry.favorite else "") + entry.summary)
            item.setIcon((FIF.PHOTO if entry.image else FIF.DOCUMENT).icon())
            item.setSizeHint(QSize(0, 38))
            self.list.addItem(item)
        if rows:
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self._select(self.list.currentRow())
        self.status.setText("双击记录可复制" if rows else "没有匹配的记录" if self.history.entries else "尚无记录")

    def _select(self, index):
        entry = self.visible_entries[index] if 0 <= index < len(self.visible_entries) else None
        self.current = entry
        for button in (self.copy_btn, self.send, self.favorite, self.remove_btn):
            button.setEnabled(entry is not None)
        image = bool(entry and entry.image)
        self.detail.set_hint(entry.time if entry else "")
        self.favorite.setIcon(FIF.UNPIN if entry and entry.favorite else FIF.HEART)
        self.favorite.setToolTip("取消收藏" if entry and entry.favorite else "收藏")
        self.send.setText("提取文字" if image else "去翻译")
        self.send.setIcon(FIF.CLIPPING_TOOL if image else FIF.LANGUAGE)
        self.text.setPlainText(entry.value if entry and not image else "")
        self.text.setPlaceholderText("选择一条记录查看内容" if self.history.entries else "点击「记录当前内容」，或开启自动记录后再复制")
        self.picture.clear()
        self.preview.setCurrentWidget(self.picture if image else self.text)
        self._preview_image()

    def _preview_image(self):
        if self.current is not None and self.current.image:
            size = self.preview.size()
            if size.isValid() and not size.isEmpty():
                image = self.current.value.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.picture.setPixmap(QPixmap.fromImage(image))

    def _remove(self):
        self.history.entries.remove(self.current)
        self.history.changed.emit()

    def _favorite(self):
        entry = self.current
        entry.favorite = not entry.favorite
        self.history.changed.emit()
        if entry in self.visible_entries:
            self.list.setCurrentRow(self.visible_entries.index(entry))
        self.status.setText("已收藏，本次运行中保留" if entry.favorite else "已取消收藏")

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
