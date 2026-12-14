"""本地文字识别，以及 OCR 和翻译共用的图片导入、框选和任务生命周期。"""
from __future__ import annotations

from pathlib import Path
from threading import Event

from PySide6.QtCore import QBuffer, QEvent, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    ComboBox, FluentIcon as FIF, PlainTextEdit, PrimaryPushButton, PushButton,
    TransparentPushButton,
)

from core import ocr, translation
from ui.common import Card
from ui.screen_capture import ScreenCapture
from ui.tools.base import DropFilter, ToolView, caption, copy_text, local_paths
from ui.widgets.components import ElidedCaptionLabel

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif"}
MAX_PIXELS = 40_000_000
MAX_SIDE = 4096


def _read_image(source: str | QImage, language: str):
    """只把小预览和识别结果传回主线程，限制解码和 PNG 编码开销。"""
    if isinstance(source, str):
        path = Path(source)
        if path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
            raise ValueError("请选择一张本地图片。")
        if path.stat().st_size > 32 * 1024**2:
            raise ValueError("图片超过 32 MB，请压缩或裁剪后重试。")
        reader = QImageReader(source)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.width() * size.height() > MAX_PIXELS:
            raise ValueError("图片超过 4000 万像素，请裁剪后重试。")
        image = reader.read()
    else:
        image = QImage(source)
    if image.isNull():
        raise ValueError("无法读取图片，请确认格式或改用 PNG、JPG。")
    if image.width() * image.height() > MAX_PIXELS:
        raise ValueError("图片超过 4000 万像素，请裁剪后重试。")
    if max(image.width(), image.height()) > MAX_SIDE:
        image = image.scaled(MAX_SIDE, MAX_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    image.setDevicePixelRatio(1)
    if image.hasAlphaChannel():
        white = QImage(image.size(), QImage.Format_RGB32)
        white.fill(Qt.white)
        with QPainter(white) as painter:
            painter.drawImage(0, 0, image)
        image = white
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("图片解码失败，请尝试其他图片。")
    text = ocr.recognize_image(bytes(buffer.data()), language)
    if not text.strip():
        raise ValueError("没有识别出文字，请检查原文语言或换一张更清晰的图片。")
    return text, image.scaled(160, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _language_box(auto: bool):
    combo = ComboBox()
    combo.setMinimumWidth(138)
    combo.setAccessibleName("原文语言" if auto else "目标语言")
    if auto:
        combo.addItem("自动检测", userData="auto")
    for code, label in translation.LANGUAGES.items():
        combo.addItem(label, userData=code)
    return combo


class ImageTextView(ToolView):
    """共同的输入区与图片处理流程。只有截图翻译可显式指定识别后的后续动作。"""

    def __init__(self, hub, parent=None, *, translate=False):
        super().__init__(hub, parent)
        self._cancel = Event()
        self._operation = ""
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(14)
        self.toolbar = QBoxLayout(QBoxLayout.LeftToRight)
        self.languages = QHBoxLayout()
        self.source = _language_box(True)
        self.languages.addWidget(self.source)
        self.languages.addStretch(1)
        self.toolbar.addLayout(self.languages, 1)
        self.images = QHBoxLayout()
        self.choose_btn = PushButton(FIF.PHOTO, "选择图片")
        self.choose_btn.clicked.connect(self._choose)
        self.paste_btn = PushButton(FIF.PASTE, "粘贴图片")
        self.paste_btn.clicked.connect(self._paste_image)
        self.capture = ScreenCapture(self, translate=translate)
        self.capture_btn = PrimaryPushButton(FIF.CUT, "截图翻译" if translate else "截图识别")
        self.capture_btn.clicked.connect(lambda: self.capture.start(hide_window=True))
        self.capture.cancelled.connect(self._capture_cancelled)
        for button in (self.choose_btn, self.paste_btn, self.capture_btn):
            self.images.addWidget(button)
        self.toolbar.addLayout(self.images)
        self.root.addLayout(self.toolbar)

        self.panes = QBoxLayout(QBoxLayout.LeftToRight)
        self.panes.setSpacing(16)
        self.original = Card("原文" if translate else "识别结果", "0 字")
        self.clear_btn = TransparentPushButton(FIF.DELETE, "清空")
        self.clear_btn.clicked.connect(self._clear)
        self.original.head_right.addWidget(self.clear_btn)
        self.input = PlainTextEdit()
        self.input.setAccessibleName("原文" if translate else "识别结果")
        self.input.setTabChangesFocus(True)
        self.original.body.addWidget(self.input, 1)
        self.panes.addWidget(self.original, 1)
        self.editors = [self.input]
        self.root.addLayout(self.panes)

        self.preview = QWidget(self)
        preview_row = QHBoxLayout(self.preview)
        preview_row.setContentsMargins(0, 0, 0, 0)
        self.thumbnail = QLabel()
        self.image_name = ElidedCaptionLabel("")
        self.image_name.setTextFormat(Qt.PlainText)
        preview_row.addWidget(self.thumbnail)
        preview_row.addWidget(self.image_name, 1)
        self.preview.hide()
        self.root.addWidget(self.preview)

        self.actions = QHBoxLayout()
        self.status = caption()
        self.status.setTextFormat(Qt.PlainText)
        self.actions.addWidget(self.status, 1)
        self.stop_btn = PushButton("取消")
        self.stop_btn.clicked.connect(self._stop)
        self.stop_btn.hide()
        self.actions.addWidget(self.stop_btn)
        self.root.addLayout(self.actions)

    def _connect_inputs(self):
        self.input.textChanged.connect(self._invalidate)
        self.source.currentIndexChanged.connect(self._invalidate)
        for widget in (self, *(edit.viewport() for edit in self.editors)):
            DropFilter(widget, lambda paths: self._recognize(paths[0]),
                       lambda paths: not self._operation and len(paths) == 1
                       and Path(paths[0]).suffix.lower() in IMAGE_TYPES)
        # 只在此工具内拦截快捷键，覆盖原文、译文、语言选择和各个按钮。
        for widget in [*self.findChildren(QWidget), self.hub.back_btn]:
            if widget.focusPolicy() != Qt.NoFocus:
                widget.installEventFilter(self)
        self.hub.viewport().installEventFilter(self)
        self._invalidate()
        self._fit_editors()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_editors()

    def _fit_editors(self):
        compact = self.width() < self.languages.minimumSize().width() + self.images.minimumSize().width() + 16
        self.toolbar.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        stacked = len(self.editors) > 1 and self.width() < 680
        self.panes.setDirection(QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)
        room = self.hub.viewport().height() - (364 if self.preview.isHidden() else 426)
        if compact:
            room -= 40
        height = 160 if stacked else min(390, max(132, room))
        for edit in self.editors:
            if edit.minimumHeight() != height or edit.maximumHeight() != height:
                edit.setFixedHeight(height)

    def _capture_cancelled(self):
        if self.capture.error:
            self._message(self.capture.error, True)

    def on_enter(self):
        self.input.setFocus()

    def can_release(self):
        # 不将输入内容写入配置，也不在页面超时回收时丢掉未清空的草稿。
        return self.input.document().isEmpty() and not self._operation and not self.capture.active

    def shutdown(self):
        self._cancel.set()
        self.capture.cancel()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.hub.viewport() and self.isVisible():
            self._fit_editors()
        if event.type() == QEvent.KeyPress and self.isVisible():
            if event.matches(QKeySequence.Paste):
                if not self._operation and not self._paste_image(quiet=True):
                    if obj is self.input:
                        return False
                    self.input.setFocus()
                    self.input.paste()
                return True
        return super().eventFilter(obj, event)

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要识别的图片", "", "图片 (*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff)")
        if path:
            self._recognize(path)

    def _paste_image(self, *, quiet=False):
        mime = QApplication.clipboard().mimeData()
        if mime is not None:
            if mime.hasImage():
                self._recognize(QApplication.clipboard().image())
                return True
            paths = local_paths(mime)
            if paths and Path(paths[0]).suffix.lower() in IMAGE_TYPES:
                if len(paths) == 1:
                    self._recognize(paths[0])
                else:
                    self._message("请一次粘贴一张图片。", True)
                return True
        if not quiet:
            self._message("剪贴板里没有图片，请先复制图片或截图。", True)
        return False

    def _recognize(self, source, *, name="", after=None):
        if self._operation:
            self._message("正在处理上一项任务，请稍后再试。", True)
            return False
        name = name or (Path(source).name if isinstance(source, str) else "剪贴板图片")
        self._begin("ocr", "正在本机识别图片文字…")
        recognized_revision = None

        def recognized(result):
            nonlocal recognized_revision
            if self._cancel.is_set():
                return
            text, image = result
            self.input.selectAll()
            self.input.insertPlainText(text)
            self.thumbnail.setPixmap(QPixmap.fromImage(image).scaled(
                80, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.image_name.setText(name)
            self.preview.show()
            self._fit_editors()
            recognized_revision = self.input.document().revision()
            if after is None:
                self._recognized()

        def finished():
            self._finished()
            # 仅衔接本次成功识别的内容，失败、取消和外部更换草稿均不触发联网。
            if (after is not None and not self._cancel.is_set()
                    and recognized_revision == self.input.document().revision()):
                after()

        self.run(_read_image, recognized, args=(source, self.source.currentData()),
                 on_error=self._failed, on_finished=finished)
        return True

    def _begin(self, operation, status):
        self._operation = operation
        self._cancel.clear()
        self._message(status)
        self._sync_buttons()

    def _stop(self):
        self._cancel.set()
        self.stop_btn.setEnabled(False)
        self._message("正在停止…")

    def _failed(self, msg):
        self._message(msg.partition(": ")[2] or msg, True)

    def _finished(self):
        self._operation = ""
        if self._cancel.is_set():
            self._message("已取消。")
        self._sync_buttons()

    def _message(self, text, error=False):
        if getattr(self, "_error", False) != error:
            self._error = error
            self.status.setTextColor(QColor("#DC2626" if error else "#5B6779"),
                                     QColor("#F87171" if error else "#AAB4C3"))
        if self.status.text() != text:
            self.status.setText(text)

    def _sync_buttons(self):
        idle = not self._operation
        self.input.setReadOnly(not idle)
        for widget in (self.source, self.capture_btn, self.choose_btn, self.paste_btn):
            widget.setEnabled(idle)
        self.stop_btn.setVisible(not idle)
        self.stop_btn.setEnabled(not idle)
        self._sync_text_actions(self.input.toPlainText())

    def _sync_text_actions(self, text):
        self.clear_btn.setEnabled(not self._operation and (bool(text) or not self.preview.isHidden()))

    def _invalidate(self, *_):
        text = self.input.toPlainText()
        self.original.set_hint(f"{len(text)} 字")
        self._sync_text_actions(text)

    def _clear(self):
        self.preview.hide()
        self.thumbnail.clear()
        self.image_name.setText("")
        self.input.clear()
        self.input.setFocus()
        self._fit_editors()
        self._invalidate()


class OcrView(ImageTextView):
    """只做本地识别，允许用户校对并复制结果。"""

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.languages.insertWidget(0, caption("识别语言"))
        self.source.setAccessibleName("识别语言")
        self.source.setItemText(0, "系统首选语言")
        self.input.setPlaceholderText("拖入图片，按 Ctrl+V 粘贴图片或点击截图识别，识别结果可直接编辑。")
        self.copy_btn = TransparentPushButton(FIF.COPY, "复制文字")
        self.copy_btn.clicked.connect(lambda: copy_text(self, self.input.toPlainText(), "识别结果"))
        self.original.head_right.addWidget(self.copy_btn)
        self.capture.captured.connect(lambda image: self._recognize(image, name="屏幕截图"))
        self.root.addWidget(caption("使用 Windows 本地文字识别，图片和文字均不会上传。识别不准确时，请选择对应语言后重新导入图片。"))
        self._connect_inputs()

    def recognize_image(self, image: QImage):
        return self._recognize(image)

    def _sync_text_actions(self, text):
        super()._sync_text_actions(text)
        self.copy_btn.setEnabled(not self._operation and bool(text.strip()))

    def _recognized(self):
        self._message("识别完成，可编辑或复制文字。")

    def _invalidate(self, *_):
        super()._invalidate()
        self._message("支持本地文件、Ctrl+V 粘贴和框选截图")
