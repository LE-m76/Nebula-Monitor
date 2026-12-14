"""文字及图片翻译。框选确认后自动翻译，导入及粘贴图片只填入原文。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage
from qfluentwidgets import (
    FluentIcon as FIF, PlainTextEdit, PrimaryPushButton, TransparentPushButton, TransparentToolButton,
)

from core import translation
from ui.common import Card
from ui.tools.base import caption, copy_text, tip
from ui.tools.ocr_view import ImageTextView, _language_box


class TranslateView(ImageTextView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent, translate=True)
        self._detected = "auto"
        self.target = _language_box(False)
        self.swap = tip(TransparentToolButton(FIF.SYNC), "交换原文与译文语言")
        self.swap.setAccessibleName("交换语言")
        self.swap.clicked.connect(self._swap)
        self.languages.insertWidget(1, self.swap)
        self.languages.insertWidget(2, self.target)
        tip(self.capture_btn, "框选截图并翻译 (Ctrl+Alt+Q)")
        self.capture.captured.connect(self.translate_image)
        self.input.setPlaceholderText("输入文字，拖入图片或按 Ctrl+V 粘贴截图")
        self.result = Card("译文")
        self.copy_btn = TransparentPushButton(FIF.COPY, "复制译文")
        self.copy_btn.clicked.connect(lambda: copy_text(self, self.output.toPlainText(), "译文"))
        self.result.head_right.addWidget(self.copy_btn)
        self.output = PlainTextEdit()
        self.output.setAccessibleName("译文")
        self.output.setPlaceholderText("翻译结果将显示在这里")
        self.output.setReadOnly(True)
        self.output.setTabChangesFocus(True)
        self.result.body.addWidget(self.output, 1)
        self.panes.addWidget(self.result, 1)
        self.editors.append(self.output)
        self.run_btn = PrimaryPushButton(FIF.LANGUAGE, "翻译")
        self.run_btn.setMinimumWidth(120)
        self.run_btn.clicked.connect(self._translate)
        self.actions.addWidget(self.run_btn)
        self.root.addWidget(caption("图片由 Windows 在本机识别。点击翻译或确认截图后，仅原文会发送给 MyMemory，请勿提交敏感信息。"))
        self.target.currentIndexChanged.connect(self._invalidate)
        self._connect_inputs()

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.KeyPress and self.isVisible()
                and event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() & Qt.ControlModifier):
            self.run_btn.click()
            return True
        return super().eventFilter(obj, event)

    def translate_image(self, image: QImage):
        """仅用于已在截图选框中确认「发送给 MyMemory」的截图。"""
        return self._recognize(image, name="屏幕截图", after=self._translate)

    def import_text(self, text):
        """从剪贴板管理器导入纯文本，保留撤销能力，等待用户确认翻译。"""
        self.preview.hide()
        self.thumbnail.clear()
        self.image_name.setText("")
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
        self._begin("translate", "正在翻译…")

        def job(progress):
            return translation.translate(text, source, target, cancel=self._cancel, progress=progress)

        def translated(result):
            if self._cancel.is_set():
                return
            self._detected = result.source
            self.output.setPlainText(result.text)
            detected = translation.LANGUAGES.get(result.source)
            self._message(f"翻译完成 · 检测到{detected}" if detected and source == "auto" else "翻译完成")

        self.run(job, translated, progress=self._message, on_error=self._failed,
                 on_finished=self._finished)

    def _sync_buttons(self):
        super()._sync_buttons()
        self.target.setEnabled(not self._operation)
        self.swap.setEnabled(not self._operation)
        self.run_btn.setText({"ocr": "识别中…", "translate": "翻译中…"}.get(self._operation, "翻译"))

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
        self._detected = "auto"
        text = self.input.toPlainText()
        length = len(text)
        self.original.set_hint(f"{length} 字")
        if length > translation.MAX_CHARS:
            self._message(f"单次最多翻译 {translation.MAX_CHARS} 个字符，请分批翻译。", True)
        elif self.source.currentData() == self.target.currentData():
            self._message("请选择不同的原文和译文语言。", True)
        else:
            self._message("Ctrl+Enter 快速翻译")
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
