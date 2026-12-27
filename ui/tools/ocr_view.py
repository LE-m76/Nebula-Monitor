"""本地文字识别，以及 OCR 和翻译共用的图片导入、框选和任务生命周期。"""
from __future__ import annotations

from pathlib import Path
from threading import Event

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QImage, QImageReader, QKeySequence, QPainter, QPainterPath, QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QFileDialog, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    ComboBox, FluentIcon as FIF, MessageBoxBase, PlainTextEdit, PrimaryPushButton, PushButton,
    TransparentPushButton, TransparentToolButton, isDarkTheme, qconfig,
)

from core import ocr, translation
from ui import theme
from ui.common import Card
from ui.screen_capture import ScreenCapture
from ui.tools.base import (
    DropFilter, InfoLine, StatusBadge, ToolBar, ToolView, caption, copy_text, local_paths, tip,
)
from ui.widgets.components import ElidedCaptionLabel, ElidedStrongLabel, ui_font

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif"}
MAX_PIXELS = 40_000_000
MAX_SIDE = 4096
PREVIEW_SIDE = 1600       # 预览图上限：够全幅显示，又不长期占用大块内存


def _read_image(source: str | QImage, language: str):
    """只把预览图和识别结果传回主线程，限制解码和 PNG 编码开销。"""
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
    original = QSize(image.width(), image.height())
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
    if max(image.width(), image.height()) > PREVIEW_SIDE:
        image = image.scaled(PREVIEW_SIDE, PREVIEW_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return text, image, original


def _language_box(auto: bool):
    combo = ComboBox()
    combo.setMinimumWidth(132)
    combo.setAccessibleName("原文语言" if auto else "目标语言")
    if auto:
        combo.addItem("自动检测", userData="auto")
    for code, label in translation.LANGUAGES.items():
        combo.addItem(label, userData=code)
    return combo


def _tone(name: str) -> tuple[QColor, QColor]:
    """状态色的（浅色, 深色）对，供 qfluentwidgets 标签的 setTextColor 使用。"""
    return QColor(theme._LIGHT[name]), QColor(theme._DARK[name])


def show_image_dialog(parent: QWidget, image: QImage, title: str) -> None:
    """查看大图：按窗口可用空间等比缩放。"""
    if image is None or image.isNull():
        return
    dialog = MessageBoxBase(parent.window())
    head = ElidedStrongLabel(title, mode=Qt.ElideMiddle)
    dialog.viewLayout.addWidget(head)
    screen = parent.window().size()
    limit = QSize(max(320, min(960, screen.width() - 160)), max(220, min(640, screen.height() - 220)))
    shown = image.scaled(limit, Qt.KeepAspectRatio, Qt.SmoothTransformation) \
        if image.width() > limit.width() or image.height() > limit.height() else image
    label = QLabel()
    label.setPixmap(QPixmap.fromImage(shown))
    label.setAlignment(Qt.AlignCenter)
    dialog.viewLayout.addWidget(label)
    meta = caption(f"{image.width()} × {image.height()} 预览", wrap=False)
    dialog.viewLayout.addWidget(meta)
    dialog.widget.setMinimumWidth(min(limit.width() + 48, max(360, shown.width() + 48)))
    dialog.yesButton.setText("关闭")
    dialog.cancelButton.hide()
    dialog.exec()
    dialog.deleteLater()


# ================================================================ 附件缩略图
class _Thumb(QLabel):
    """圆角裁切的缩略图（保留 QLabel 的 setPixmap / clear 接口）。"""

    def __init__(self, w=44, h=32, parent=None):
        super().__init__(parent)
        self.setFixedSize(w, h)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 4, 4)
        p.fillPath(path, QColor(theme.TRACK))
        pix = self.pixmap()
        if pix is not None and not pix.isNull():
            p.save()
            p.setClipPath(path)
            # 居中裁切填满，缩略图看起来更整齐
            scaled = pix.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            p.drawPixmap(int((self.width() - scaled.width()) / 2), int((self.height() - scaled.height()) / 2), scaled)
            p.restore()
        p.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()


class ImageChip(QWidget):
    """原文卡片里的图片附件：缩略图 + 名称 + 尺寸 + 移除；点击查看大图。"""

    opened = Signal()
    removed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(48)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("图片附件，按 Enter 查看大图")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(10)
        self.thumbnail = _Thumb(48, 36)
        lay.addWidget(self.thumbnail)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.setContentsMargins(0, 0, 0, 0)
        self.name = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.name.setTextFormat(Qt.PlainText)
        self.name.setTextColor(_tone("TEXT")[0], _tone("TEXT")[1])
        self.meta = ElidedCaptionLabel("")
        self.meta.setTextColor(_tone("TEXT_FAINT")[0], _tone("TEXT_FAINT")[1])
        texts.addWidget(self.name)
        texts.addWidget(self.meta)
        lay.addLayout(texts, 1)
        self.remove_btn = tip(TransparentToolButton(FIF.CLOSE), "移除图片")
        self.remove_btn.setAccessibleName("移除图片")
        self.remove_btn.setFixedSize(28, 28)
        self.remove_btn.setIconSize(QSize(10, 10))
        self.remove_btn.clicked.connect(self.removed)
        lay.addWidget(self.remove_btn)
        tip(self, "点击查看大图")
        qconfig.themeChanged.connect(self.update)

    def set_image(self, image: QImage, name: str, meta: str) -> None:
        self.thumbnail.setPixmap(QPixmap.fromImage(
            image.scaled(96, 72, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)))
        self.name.setText(name)
        self.meta.setText(meta)

    def clear(self) -> None:
        self.thumbnail.clear()
        self.name.setText("")
        self.meta.setText("")

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.opened.emit()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.opened.emit()
            return
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.removed.emit()
            return
        super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QColor(theme.CARD_ALT))
        focus = self.hasFocus() and QApplication.mouseButtons() == Qt.NoButton and not self._hover
        p.setPen(QPen(QColor(theme.accent() if focus else theme.BORDER_STRONG if self._hover else theme.BORDER),
                      1.5 if focus else 1))
        p.drawRoundedRect(r, 6, 6)
        p.end()


# ================================================================ OCR 图片区（拖放区 / 适应预览）
class ImageCanvas(QWidget):
    """无图时是拖放区（点击选择图片），有图时等比缩放显示；识别中盖一层半透明遮罩。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: QImage | None = None
        self._cache: QPixmap | None = None
        self._hover = self._drag = self._busy = False
        self.setMinimumHeight(160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("图片区域：拖入图片、Ctrl+V 粘贴或点击选择")
        qconfig.themeChanged.connect(self.update)

    def set_image(self, image: QImage | None) -> None:
        self._image = image
        self._cache = None
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击查看大图" if image is not None else "")
        self.update()

    def image(self):
        return self._image

    def set_drag(self, on: bool) -> None:
        self._drag = on
        self.update()

    def set_busy(self, on: bool) -> None:
        self._busy = on
        self.update()

    def resizeEvent(self, e):
        self._cache = None
        super().resizeEvent(e)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()) and not self._busy:
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not self._busy:
            self.clicked.emit()
            return
        super().keyPressEvent(e)

    def _pixmap(self, area: QSize) -> QPixmap:
        if self._cache is None or self._cache.size() != area:
            img = self._image
            if img.width() > area.width() or img.height() > area.height():
                img = img.scaled(area, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self._cache = QPixmap.fromImage(img)
        return self._cache

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        accent = QColor(theme.accent())
        dark = isDarkTheme()
        focus = self.hasFocus() and QApplication.mouseButtons() == Qt.NoButton and not self._hover
        if self._image is None:
            fill = QColor(255, 255, 255, 8) if dark else QColor(0, 0, 0, 5)
            if self._drag or self._hover:
                fill = QColor(accent)
                fill.setAlpha((30 if self._drag else 16) if dark else (18 if self._drag else 9))
            pen = QPen(accent if (self._drag or self._hover or focus) else QColor(theme.BORDER_STRONG), 1.4)
            pen.setStyle(Qt.CustomDashLine)
            pen.setDashPattern([5, 4])
            p.setPen(pen)
            p.setBrush(fill)
            p.drawRoundedRect(r, 8, 8)
            # 图标 + 标题 + 说明
            cy = r.center().y()
            side = 30
            icon_rect = QRectF(r.center().x() - side / 2, cy - 44, side, side)
            color = accent if (self._drag or self._hover) else QColor(theme.TEXT_SUB)
            FIF.PHOTO.render(p, icon_rect, fill=color.name())
            p.setPen(QColor(theme.TEXT))
            p.setFont(ui_font(14, QFont.Weight.DemiBold))
            title = "松开即可识别" if self._drag else "拖入图片、Ctrl+V 粘贴或截图识别"
            fm = QFontMetrics(p.font())
            p.drawText(QRectF(r.left() + 12, cy - 6, r.width() - 24, 22), Qt.AlignCenter,
                       fm.elidedText(title, Qt.ElideRight, int(r.width() - 24)))
            p.setPen(QColor(theme.TEXT_SUB))
            p.setFont(ui_font(12))
            fm = QFontMetrics(p.font())
            sub = "也可点击此处选择图片 · PNG、JPG、BMP、WebP、TIFF"
            p.drawText(QRectF(r.left() + 12, cy + 18, r.width() - 24, 20), Qt.AlignCenter,
                       fm.elidedText(sub, Qt.ElideRight, int(r.width() - 24)))
        else:
            p.setPen(QPen(QColor(accent if (self._drag or focus) else theme.BORDER), 1.4 if self._drag else 1))
            p.setBrush(QColor(theme.CARD_ALT))
            p.drawRoundedRect(r, 8, 8)
            area = r.adjusted(12, 12, -12, -12).toRect().size()
            if area.width() > 8 and area.height() > 8:
                pix = self._pixmap(area)
                x = r.center().x() - pix.width() / 2
                y = r.center().y() - pix.height() / 2
                p.drawPixmap(QPointF(x, y), pix)
                p.setPen(QPen(QColor(theme.BORDER), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(x - 0.5, y - 0.5, pix.width() + 1, pix.height() + 1))
        if self._busy:
            scrim = QColor(theme.CARD)
            scrim.setAlpha(200)
            p.setPen(Qt.NoPen)
            p.setBrush(scrim)
            p.drawRoundedRect(r, 8, 8)
            p.setPen(QColor(theme.TEXT_SUB))
            p.setFont(ui_font(13))
            p.drawText(r, Qt.AlignCenter, "正在本机识别…")
        p.end()


class ImageTextView(ToolView):
    """共同的输入区与图片处理流程。只有截图翻译可显式指定识别后的后续动作。"""

    def __init__(self, hub, parent=None, *, translate=False):
        super().__init__(hub, parent)
        self._translate_mode = translate
        self._cancel = Event()
        self._operation = ""
        self._error = False
        self._image: QImage | None = None
        self._image_meta = ""
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(16)

        # ---- 工具栏：语言组 | 图片组
        self.toolbar = ToolBar(self)
        self.languages = self.toolbar.left
        self.images = self.toolbar.right
        self.source = _language_box(True)
        self.languages.addWidget(self.source)
        self.choose_btn = TransparentPushButton(FIF.PHOTO, "选择图片")
        self.choose_btn.clicked.connect(self._choose)
        self.paste_btn = TransparentPushButton(FIF.PASTE, "粘贴图片")
        self.paste_btn.clicked.connect(self._paste_image)
        self.capture = ScreenCapture(self, translate=translate)
        self.capture_btn = (PushButton if translate else PrimaryPushButton)(
            FIF.CUT, "截图翻译" if translate else "截图识别")
        self.capture_btn.clicked.connect(lambda: self.capture.start(hide_window=True))
        self.capture.cancelled.connect(self._capture_cancelled)
        self.images.addWidget(self.choose_btn)
        self.images.addWidget(self.paste_btn)
        self.toolbar.add_divider(self.images)
        self.images.addWidget(self.capture_btn)
        self.root.addWidget(self.toolbar)

        # ---- 编辑区与状态
        self.panes = QBoxLayout(QBoxLayout.LeftToRight)
        self.panes.setSpacing(16)
        self.original = Card("原文" if translate else "识别结果", "0 字")
        self.clear_btn = TransparentPushButton(FIF.DELETE, "清空")
        self.clear_btn.clicked.connect(self._clear)
        self.input = PlainTextEdit()
        self.input.setAccessibleName("原文" if translate else "识别结果")
        self.input.setTabChangesFocus(True)
        self.editors = [self.input]

        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        self.status = StatusBadge()
        self.actions.addWidget(self.status, 1, Qt.AlignLeft | Qt.AlignVCenter)
        self.actions.addStretch(0)
        self.stop_btn = PushButton(FIF.CANCEL, "取消")
        self.stop_btn.clicked.connect(self._stop)
        self.stop_btn.hide()
        self.actions.addWidget(self.stop_btn)

    # ------------------------------------------------------------ 图片状态（由子类展示）
    def _has_image(self) -> bool:
        return self._image is not None

    def _set_image(self, image: QImage, name: str, original: QSize) -> None:
        self._image = image
        self._image_meta = f"{original.width()} × {original.height()}"
        self.image_name.setText(name)
        self._show_image()

    def _reset_image(self) -> None:
        self._image = None
        self._image_meta = ""
        self.image_name.setText("")
        self._show_image()

    def _show_image(self) -> None:
        raise NotImplementedError

    def _open_image(self) -> None:
        if self._image is not None:
            show_image_dialog(self, self._image, self.image_name.fullText() or "图片")

    # ------------------------------------------------------------ 布局
    def _connect_inputs(self):
        self.input.textChanged.connect(self._invalidate)
        self.source.currentIndexChanged.connect(self._invalidate)
        for widget in (self, *self._drop_targets()):
            DropFilter(widget, lambda paths: self._recognize(paths[0]),
                       lambda paths: not self._operation and len(paths) == 1
                       and Path(paths[0]).suffix.lower() in IMAGE_TYPES,
                       self._drag_hover)
        # 只在此工具内拦截快捷键，覆盖原文、译文、语言选择和各个按钮。
        for widget in [*self.findChildren(QWidget), self.hub.back_btn]:
            if widget.focusPolicy() != Qt.NoFocus:
                widget.installEventFilter(self)
        self.hub.viewport().installEventFilter(self)
        self._invalidate()
        self._fit_editors()

    def _drop_targets(self):
        return [edit.viewport() for edit in self.editors]

    def _drag_hover(self, on: bool) -> None:
        pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_editors()

    def _stack_width(self) -> int:
        return 720

    def _fit_editors(self):
        stacked = self.width() < self._stack_width()
        direction = QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight
        if self.panes.direction() != direction:
            self.panes.setDirection(direction)
        if stacked:
            height = 180
        else:
            # 让整个工具正好填满可视区域：可视高度 − 工具顶部位置 − 除编辑框外的高度 − 页面底边距
            chrome = self.root.sizeHint().height() - self.input.height()
            room = self.hub.viewport().height() - self.y() - chrome - 28
            height = min(560, max(150, room))
        self._apply_editor_height(height, stacked)

    def _apply_editor_height(self, height, stacked):
        if self.input.minimumHeight() != height or self.input.maximumHeight() != height:
            self.input.setFixedHeight(height)

    def _capture_cancelled(self):
        if self.capture.error:
            self._message(self.capture.error, True)

    def on_enter(self):
        self.input.setFocus()

    def can_release(self):
        # 不将输入内容写入配置，也不在页面超时回收时丢掉未清空的草稿。
        return (self.input.document().isEmpty() and not self._has_image()
                and not self._operation and not self.capture.active)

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
        if self._operation:
            return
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
            text, image, original = result
            self.input.selectAll()
            self.input.insertPlainText(text)
            self._set_image(image, name, original)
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
        self._sync_buttons()
        self._message(status)

    def _stop(self):
        self._cancel.set()
        self.stop_btn.setEnabled(False)
        self._message("正在停止…")

    def _failed(self, msg):
        self._message(msg.partition(": ")[2] or msg, True)

    def _finished(self):
        self._operation = ""
        if self._cancel.is_set():
            self._message("已取消。", kind="warn")
        else:
            # 完成后把「忙碌」胶囊换成对应的完成 / 提示样式
            self._message(self.status.text(), self._error)
        self._sync_buttons()

    def _message(self, text, error=False, kind=None):
        self._error = error
        if kind is None:
            kind = "error" if error else "busy" if self._operation else \
                "ok" if "完成" in text else "info"
        self.status.set_state(text, kind)

    def _sync_buttons(self):
        idle = not self._operation
        self.input.setReadOnly(not idle)
        for widget in (self.source, self.capture_btn, self.choose_btn, self.paste_btn):
            widget.setEnabled(idle)
        self.stop_btn.setVisible(not idle)
        self.stop_btn.setEnabled(not idle)
        self._sync_text_actions(self.input.toPlainText())

    def _sync_text_actions(self, text):
        self.clear_btn.setEnabled(not self._operation and (bool(text) or self._has_image()))

    def _invalidate(self, *_):
        text = self.input.toPlainText()
        self.original.set_hint(f"{len(text)} 字")
        self._sync_text_actions(text)

    def _clear(self):
        self._reset_image()
        self.input.clear()
        self.input.setFocus()
        self._fit_editors()
        self._invalidate()


class OcrView(ImageTextView):
    """只做本地识别，允许用户校对并复制结果。宽屏左图右文，窄屏上下堆叠。"""

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        lang_label = caption("识别语言", wrap=False)
        self.languages.insertWidget(0, lang_label)
        self.languages.insertSpacing(1, 4)
        self.source.setAccessibleName("识别语言")
        self.source.setItemText(0, "系统首选语言")
        self.source.setMinimumWidth(150)

        # 左：图片
        self.image_card = Card("图片")
        # 名称与尺寸合并显示在标题旁的提示里；标签本身只保存完整文件名。
        self.image_name = ElidedCaptionLabel("", self.image_card, mode=Qt.ElideMiddle)
        self.image_name.setTextFormat(Qt.PlainText)
        self.image_name.hide()
        self.remove_image_btn = tip(TransparentToolButton(FIF.CLOSE), "移除图片")
        self.remove_image_btn.setAccessibleName("移除图片")
        self.remove_image_btn.setFixedSize(30, 30)
        self.remove_image_btn.setIconSize(QSize(11, 11))
        self.remove_image_btn.clicked.connect(self._remove_image)
        self.image_card.head_right.addWidget(self.remove_image_btn)
        self.preview = ImageCanvas()
        self.preview.clicked.connect(lambda: self._open_image() if self._has_image() else self._choose())
        self.image_card.body.addWidget(self.preview, 1)
        self.panes.addWidget(self.image_card, 1)

        # 右：识别结果
        self.copy_btn = TransparentPushButton(FIF.COPY, "复制")
        self.copy_btn.clicked.connect(lambda: copy_text(self, self.input.toPlainText(), "识别结果"))
        self.translate_btn = TransparentPushButton(FIF.LANGUAGE, "去翻译")
        self.translate_btn.setToolTip("将文字带到翻译页，确认后再翻译")
        self.translate_btn.clicked.connect(self._send_to_translate)
        self.original.head_right.addWidget(self.translate_btn)
        self.original.head_right.addWidget(self.copy_btn)
        self.original.head_right.addWidget(self.clear_btn)
        self.input.setPlaceholderText("识别出的文字会显示在这里，可直接校对和编辑。")
        self.original.body.addWidget(self.input, 1)
        self.original.body.addLayout(self.actions)
        self.panes.addWidget(self.original, 1)
        self.root.addLayout(self.panes)
        self.root.addWidget(InfoLine("使用 Windows 本地文字识别，图片和文字均不会上传。识别不准确时，请选择对应语言后重新导入图片。",
                                     FIF.INFO))
        self.capture.captured.connect(lambda image: self._recognize(image, name="屏幕截图"))
        self._show_image()
        self._connect_inputs()

    def _drop_targets(self):
        return [self.preview, *super()._drop_targets()]

    def _drag_hover(self, on: bool) -> None:
        self.preview.set_drag(on and not self._operation)

    def _stack_width(self) -> int:
        return 760

    def _apply_editor_height(self, height, stacked):
        super()._apply_editor_height(height, stacked)
        self.preview.setMinimumHeight(200 if stacked else 160)

    def _show_image(self):
        has = self._has_image()
        self.preview.set_image(self._image)
        self.remove_image_btn.setVisible(has)
        name = self.image_name.fullText()
        hint = self.image_card.hint_label
        short = QFontMetrics(hint.font()).elidedText(name, Qt.ElideMiddle, 220)
        self.image_card.set_hint(f"{short} · {self._image_meta}" if has else "")
        hint.setToolTip(name if short != name else "")

    def _remove_image(self):
        self._reset_image()
        self._invalidate()

    def recognize_image(self, image: QImage):
        return self._recognize(image)

    def _sync_buttons(self):
        super()._sync_buttons()
        self.preview.set_busy(bool(self._operation))
        self.remove_image_btn.setEnabled(not self._operation)

    def _sync_text_actions(self, text):
        super()._sync_text_actions(text)
        self.copy_btn.setEnabled(not self._operation and bool(text.strip()))
        self.translate_btn.setEnabled(self.copy_btn.isEnabled())

    def _send_to_translate(self):
        text = self.input.toPlainText()
        target = self.hub.panels.get("translate")
        if target and target.busy():
            self._message("翻译页正在处理任务，请稍后重试。", kind="warn")
            return
        if text.strip():
            self.hub.open_tool("translate")
            self.hub.current_panel.import_text(text)

    def _recognized(self):
        self._message("识别完成，可编辑或复制文字。")

    def _invalidate(self, *_):
        text = self.input.toPlainText()
        lines = len([line for line in text.splitlines() if line.strip()])
        chars = len("".join(text.split()))
        self.original.set_hint(f"{lines} 行 · {chars} 字" if text else "")
        self._sync_text_actions(text)
        if not self._operation:
            self._message("")
