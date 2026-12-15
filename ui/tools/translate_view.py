"""文字及图片翻译。框选确认后自动翻译，导入及粘贴图片只填入原文。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import (
    ComboBox, FluentIcon as FIF, PlainTextEdit, PrimaryPushButton, TransparentPushButton, TransparentToolButton,
)

from core import translation
from core.config import get_settings
from ui import theme
from ui.common import Card
from ui.tools.base import InfoLine, caption, copy_text, tip
from ui.tools.ocr_view import ImageChip, ImageTextView, _language_box, _tone


class _Skeleton(QWidget):
    """译文加载骨架：几条柔和脉动的占位条，盖在译文框内容区上方。"""

    WIDTHS = (0.92, 0.78, 0.86, 0.54)

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def _tick(self):
        self._phase = (self._phase + 1) % 40
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if get_settings().animations:
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        wave = abs(20 - self._phase) / 20          # 0..1 往返
        y = 12.0
        for i, frac in enumerate(self.WIDTHS):
            c = QColor(theme.TRACK)
            c.setAlphaF(0.55 + 0.45 * ((wave + i * 0.15) % 1.0))
            p.setBrush(c)
            p.drawRoundedRect(QRectF(12, y, (self.width() - 24) * frac, 10), 5, 5)
            y += 22
        p.end()


class TranslateView(ImageTextView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent, translate=True)
        self._detected = "auto"
        self._service_key = ""
        self._service_url = ""
        cfg = get_settings()
        self.engine = ComboBox()
        self.engine.setAccessibleName("翻译引擎")
        for key, label in translation.ENGINES.items():
            self.engine.addItem(label, userData=key)
        self.engine.setMinimumWidth(168)
        self.engine.setCurrentIndex(self.engine.findData(cfg.translation_engine))
        self.options = TransparentPushButton(FIF.SETTING, "引擎设置")
        self.options.clicked.connect(self._options)
        self.privacy = InfoLine("", FIF.INFO)
        self.privacy.label.setTextFormat(Qt.PlainText)
        engine_row = QHBoxLayout()
        engine_row.setSpacing(8)
        engine_row.addWidget(caption("翻译引擎", wrap=False))
        engine_row.addWidget(self.engine)
        engine_row.addWidget(self.options)
        engine_row.addSpacing(6)
        engine_row.addWidget(self.privacy, 1, Qt.AlignVCenter)
        self.root.insertLayout(0, engine_row)

        # ---- 工具栏：原文语言 ▸ 交换 ▸ 目标语言 | 选择 / 粘贴 | 截图翻译
        self.target = _language_box(False)
        for combo, code in ((self.source, cfg.translation_source), (self.target, cfg.translation_target)):
            combo.setCurrentIndex(max(0, combo.findData(code)))
        self.swap = tip(TransparentToolButton(FIF.SYNC), "交换原文与译文语言")
        self.swap.setAccessibleName("交换语言")
        self.swap.clicked.connect(self._swap)
        self.languages.addWidget(self.swap)
        self.languages.addWidget(self.target)
        tip(self.capture_btn, "框选截图并翻译 (Ctrl+Alt+Q)")
        tip(self.choose_btn, "识别本地图片中的文字，填入原文")
        tip(self.paste_btn, "识别剪贴板里的图片，填入原文")
        self.capture.captured.connect(self.translate_image)

        # ---- 原文卡片：附件 + 输入框 + 状态与「翻译」按钮
        self.original.head_right.addWidget(self.clear_btn)
        self.preview = ImageChip()
        self.preview.opened.connect(self._open_image)
        self.preview.removed.connect(self._remove_image)
        self.preview.hide()
        self.thumbnail = self.preview.thumbnail
        self.image_name = self.preview.name
        self.original.body.addWidget(self.preview)
        self.input.setPlaceholderText("输入文字、拖入图片，或按 Ctrl+V 粘贴截图")
        self.original.body.addWidget(self.input, 1)
        self.shortcut_hint = caption("Ctrl+Enter", wrap=False)
        self.shortcut_hint.setTextColor(*_tone("TEXT_FAINT"))
        self.actions.addWidget(self.shortcut_hint)
        self.run_btn = PrimaryPushButton(FIF.LANGUAGE, "翻译")
        self.run_btn.setMinimumWidth(112)
        tip(self.run_btn, "翻译 (Ctrl+Enter)")
        self.run_btn.clicked.connect(self._translate)
        self.actions.addWidget(self.run_btn)
        self.original.body.addLayout(self.actions)
        self.panes.addWidget(self.original, 1)

        # ---- 译文卡片
        self.result = Card("译文")
        self.copy_btn = TransparentPushButton(FIF.COPY, "复制")
        tip(self.copy_btn, "复制译文")
        self.copy_btn.clicked.connect(lambda: copy_text(self, self.output.toPlainText(), "译文"))
        self.result.head_right.addWidget(self.copy_btn)
        self.output = PlainTextEdit()
        self.output.setAccessibleName("译文")
        self.output.setPlaceholderText("译文会显示在这里")
        self.output.setReadOnly(True)
        self.output.setTabChangesFocus(True)
        self.skeleton = _Skeleton(self.output.viewport())
        self.output.viewport().installEventFilter(self)
        self.result.body.addWidget(self.output, 1)
        self.panes.addWidget(self.result, 1)
        self.editors.append(self.output)
        self.root.addLayout(self.panes)

        self.engine.currentIndexChanged.connect(self._engine_changed)
        self._engine_changed()
        self.target.currentIndexChanged.connect(self._invalidate)
        self.source.currentIndexChanged.connect(self._save_languages)
        self.target.currentIndexChanged.connect(self._save_languages)
        self._connect_inputs()

    def _save_languages(self, *_):
        cfg = get_settings()
        cfg.translation_source = self.source.currentData()
        cfg.translation_target = self.target.currentData()
        cfg.save()

    def _engine_changed(self, *_):
        engine = self.engine.currentData()
        cfg = get_settings()
        changed = cfg.translation_engine != engine
        cfg.translation_engine = engine
        offline = engine == "offline"
        self.options.setVisible(engine != "mymemory")
        self.options.setText("语言包" if offline else "服务设置")
        for combo in (self.source, self.target):
            for i in range(combo.count()):
                combo.setItemEnabled(i, not offline or combo.itemData(i) in ("auto", "zh-CN", "en"))
            if offline and combo.currentData() not in ("auto", "zh-CN", "en"):
                with QSignalBlocker(combo):
                    combo.setCurrentIndex(0)
                changed = True
        if changed:
            self._save_languages()
        if self._service_url != cfg.libretranslate_url:
            self._service_key = ""
            self._service_url = cfg.libretranslate_url
        self.privacy.setText(translation.destination(cfg))
        self.privacy.label.setToolTip(translation.destination(cfg))
        self._invalidate()
        self._fit_editors()

    def _options(self):
        from ui.tools.translation_options import PacksDialog, ServiceDialog
        from core.offline_translation import install
        cfg = get_settings()
        if self.engine.currentData() == "libre":
            dialog = ServiceDialog(self.window(), cfg.libretranslate_url, self._service_key)
            if dialog.exec():
                self._service_url = cfg.libretranslate_url = dialog.endpoint
                self._service_key = dialog.secret.text().strip()
                cfg.save()
                self._engine_changed()
                self._message("已保存服务地址")
            dialog.deleteLater()
            return
        dialog = PacksDialog(self.window())
        dialog.exec()
        dialog.deleteLater()
        if dialog.choice:
            pair, path = dialog.choice
            self._begin("pack", "正在准备语言包…")
            self.run(lambda progress: install(pair, cancel=self._cancel, progress=progress, archive=path),
                     lambda _: self._message("语言包安装完成"), progress=self._message,
                     on_error=self._pack_failed, on_finished=self._finished)

    def _pack_failed(self, message):
        if not self._cancel.is_set():
            from ui.common import notify
            self._failed(message)
            notify(self, "error", "语言包安装失败", self.status.text(), duration=6500)

    def on_enter(self):
        super().on_enter()
        cfg = get_settings()
        if not self._operation and (self.engine.currentData() != cfg.translation_engine
                                    or self._service_url != cfg.libretranslate_url):
            with QSignalBlocker(self.engine):
                self.engine.setCurrentIndex(self.engine.findData(cfg.translation_engine))
            self._engine_changed()

    def can_release(self):
        return not self._service_key and super().can_release()

    # ------------------------------------------------------------ 布局
    def _apply_editor_height(self, height, stacked):
        chip = 0 if self.preview.isHidden() else self.preview.height() + self.original.body.spacing()
        super()._apply_editor_height(max(120, height - chip) if not stacked else height, stacked)
        # 横排时译文框随卡片拉伸，与原文卡片等高；竖排时固定高度
        if stacked:
            if self.output.minimumHeight() != height or self.output.maximumHeight() != height:
                self.output.setFixedHeight(height)
        else:
            self.output.setMinimumHeight(120)
            self.output.setMaximumHeight(16777215)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_skeleton()

    def _place_skeleton(self):
        self.skeleton.setGeometry(self.output.viewport().rect())

    def _show_image(self):
        if self._has_image():
            self.preview.set_image(self._image, self.image_name.fullText() or "图片",
                                   f"{self._image_meta} · 已识别为原文")
            self.preview.show()
        else:
            self.preview.hide()
            self.preview.clear()

    def _remove_image(self):
        # 只移除附件，保留已识别并可能已校对的原文
        self._reset_image()
        self._fit_editors()
        self._sync_text_actions(self.input.toPlainText())
        self.input.setFocus()

    # ------------------------------------------------------------ 行为
    def eventFilter(self, obj, event):
        if (event.type() == QEvent.KeyPress and self.isVisible()
                and event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() & Qt.ControlModifier):
            self.run_btn.click()
            return True
        if event.type() == QEvent.Resize and obj is self.output.viewport():
            self._place_skeleton()
        return super().eventFilter(obj, event)

    def translate_image(self, image: QImage):
        """截图确认后按选定引擎处理，若配置已变化则保留原文供复核。"""
        cfg = get_settings()
        same = self.engine.currentData() == cfg.translation_engine and self._service_url == cfg.libretranslate_url
        return self._recognize(image, name="屏幕截图", after=self._translate if same else None)

    def import_text(self, text):
        """从剪贴板管理器导入纯文本，保留撤销能力，等待用户确认翻译。"""
        self._reset_image()
        self.input.selectAll()
        self.input.insertPlainText(text)
        self._fit_editors()

    def _recognized(self):
        if len(self.input.toPlainText()) <= translation.MAX_CHARS and self.source.currentData() != self.target.currentData():
            self._message("已识别图片文字，校对后可按 Ctrl+Enter 翻译。")

    def _translate(self):
        if self._operation or not self.run_btn.isEnabled():
            return
        text = self.input.toPlainText()
        source, target = self.source.currentData(), self.target.currentData()
        engine = self.engine.currentData()
        if engine == "offline" and source == "auto":
            from core.offline_translation import detect_language
            detected = detect_language(text)
            if detected == target:
                target = "en" if detected == "zh-CN" else "zh-CN"
                self.target.setCurrentIndex(self.target.findData(target))
        endpoint = self._service_url
        key = self._service_key if engine == "libre" else ""
        self.output.clear()
        self.result.set_hint("")
        self._begin("translate", "正在翻译…")

        def job(progress):
            return translation.translate(text, source, target, cancel=self._cancel, progress=progress,
                                         engine=engine, endpoint=endpoint, api_key=key)

        def translated(result):
            if self._cancel.is_set():
                return
            self._detected = result.source
            self.output.setPlainText(result.text)
            detected = translation.LANGUAGES.get(result.source)
            self._message(f"翻译完成 · 检测到{detected}" if detected and source == "auto" else "翻译完成")
            pair = f"{detected or translation.LANGUAGES.get(source, '')} → {translation.LANGUAGES.get(target, '')}"
            self.result.set_hint(pair if detected or source != "auto" else "")

        self.run(job, translated, progress=self._message, on_error=self._failed,
                 on_finished=self._finished)

    def _sync_buttons(self):
        super()._sync_buttons()
        busy = self._operation == "translate"
        self.engine.setEnabled(not self._operation)
        self.options.setEnabled(not self._operation)
        self.target.setEnabled(not self._operation)
        self.swap.setEnabled(not self._operation)
        self.preview.remove_btn.setEnabled(not self._operation)
        self.run_btn.setText({"ocr": "识别中…", "translate": "翻译中…", "pack": "安装中…"}.get(self._operation, "翻译"))
        self.shortcut_hint.setVisible(not self._operation)
        self.output.setPlaceholderText("" if busy else "译文会显示在这里")
        if busy:
            self._place_skeleton()
        self.skeleton.setVisible(busy)

    def _sync_text_actions(self, text):
        idle = not self._operation
        super()._sync_text_actions(text)
        self.copy_btn.setEnabled(idle and not self.output.document().isEmpty())
        self.run_btn.setEnabled(idle and bool(text.strip())
                                and len(text) <= translation.MAX_CHARS
                                and self.source.currentData() != self.target.currentData())

    def _invalidate(self, *_):
        if not self.output.document().isEmpty():
            self.output.clear()
        self.result.set_hint("")
        self._detected = "auto"
        text = self.input.toPlainText()
        length = len(text)
        limit = translation.MAX_CHARS
        self.original.set_hint(f"{length:,} / {limit:,}")
        tone = "RED" if length > limit else "AMBER" if length >= limit * 0.9 else "TEXT_FAINT"
        self.original.hint_label.setTextColor(*_tone(tone))
        if length > limit:
            self._message(f"超出 {length - limit:,} 字，请分批翻译（单次上限 {limit:,}）", True)
        elif self.source.currentData() == self.target.currentData():
            self._message("请选择不同的原文和译文语言。", True)
        elif not self._operation:
            self._message("")
        self._sync_text_actions(text)

    def _swap(self):
        source = self.source.currentData()
        target = self.target.currentData()
        if source == "auto":
            source = self._detected if self._detected != "auto" else ("en" if target == "zh-CN" else "zh-CN")
        translated = self.output.toPlainText()
        self.source.setCurrentIndex(self.source.findData(target))
        self.target.setCurrentIndex(self.target.findData(source))
        if translated:
            self._clear()
            self.input.setPlainText(translated)
