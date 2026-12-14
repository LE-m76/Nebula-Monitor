"""离线验证翻译请求、图片文件和剪贴板交互。Qt 离屏剪贴板不接触系统剪贴板。"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
scratch = tempfile.TemporaryDirectory(prefix="nebula-translate-")
os.environ["APPDATA"] = scratch.name

from PySide6.QtCore import QEvent, QMimeData, Qt, QUrl
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import translation as tr
from ui.utilities_page import UtilitiesPage


def reply(**kwargs):
    return io.BytesIO(json.dumps(kwargs).encode())


class TranslationTests(unittest.TestCase):
    def test_autodetect_and_plain_text(self):
        result = reply(responseStatus=200, responseData={
            "translatedText": "苹果 &amp; 梨", "detectedLanguage": "en"})
        with patch.object(tr, "urlopen", return_value=result) as http:
            output = tr.translate("Apple & pear", "auto", "zh-CN")
        self.assertEqual(output, tr.Translation("苹果 & 梨", "en"))
        query = parse_qs(urlsplit(http.call_args.args[0].full_url).query)
        self.assertEqual(query, {"q": ["Apple & pear"], "langpair": ["autodetect|zh-CN"]})

    def test_long_text_keeps_spacing_and_utf8_boundaries(self):
        text = "  " + "长段落🙂" * 180 + "\r\n\n  123\t\nSecond line  "
        with patch.object(tr, "_request", side_effect=lambda s, src, dst: tr.Translation(s, src)) as req:
            self.assertEqual(tr.translate(text, "zh-CN", "en").text, text)
            self.assertGreater(req.call_count, 2)
            for call in req.call_args_list:
                self.assertLessEqual(len(call.args[0].encode()), 500)
                self.assertNotIn("\n", call.args[0])

    def test_validation_and_cancellation(self):
        with patch.object(tr, "urlopen") as http:
            for text, source in [("", "en"), ("x" * 5001, "en"), ("hi", "xx"), ("好", "zh-CN")]:
                with self.assertRaises(ValueError):
                    tr.translate(text, source, "zh-CN")
            cancel = Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                tr.translate("hello", "auto", "en", cancel=cancel)
            http.assert_not_called()

    def test_quota_bad_data_and_timeout(self):
        for response in (reply(responseStatus=429), reply(responseStatus=200, responseData=None),
                         io.BytesIO(b"[]"), io.BytesIO(b"not json")):
            with patch.object(tr, "urlopen", return_value=response), self.assertRaises(RuntimeError):
                tr.translate("hello", "en", "zh-CN")
        with patch.object(tr, "urlopen", side_effect=TimeoutError("private text")), \
                self.assertRaisesRegex(RuntimeError, "网络") as error:
            tr.translate("private text", "en", "zh-CN")
        self.assertNotIn("private text", str(error.exception))


class TranslationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == "offscreen"
        cls.page = UtilitiesPage()
        cls.page.resize(1080, 720)
        cls.page.show()
        cls.page.open_tool("translate")
        cls.view = cls.page.current_panel
        cls.image = QImage(480, 160, QImage.Format_ARGB32)
        cls.image.fill(Qt.white)
        cls.path = str(Path(scratch.name) / "中文 文件.png")
        assert cls.image.save(cls.path)
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.app.clipboard().clear()
        cls.page.shutdown()
        cls.page.close()
        cls.page.deleteLater()
        cls.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def setUp(self):
        self.view._clear()
        self.view.source.setCurrentIndex(0)
        self.view.target.setCurrentIndex(0)
        self.app.clipboard().clear()

    def wait_for_job(self):
        deadline = time.monotonic() + 5
        while (self.view._tasks or self.view._operation) and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertFalse(self.view._tasks)
        self.assertFalse(self.view._operation)

    def test_text_paste_and_shortcut(self):
        v = self.view
        self.app.clipboard().setText("Good morning!")
        QTest.keyClick(v.input, Qt.Key_V, Qt.ControlModifier)
        self.assertEqual(v.input.toPlainText(), "Good morning!")
        with patch.object(tr, "_request", return_value=tr.Translation("早上好！", "en")) as api:
            QTest.keyClick(v.input, Qt.Key_Return, Qt.ControlModifier)
            self.wait_for_job()
            api.assert_called_once_with("Good morning!", "auto", "zh-CN")
        self.assertEqual(v.output.toPlainText(), "早上好！")
        self.assertTrue(v.copy_btn.isEnabled())
        v.swap.click()
        self.assertEqual((v.source.currentData(), v.target.currentData()), ("zh-CN", "en"))
        self.assertEqual(v.input.toPlainText(), "早上好！")
        self.assertFalse(v.output.toPlainText())

    def test_images_stay_local_until_translate(self):
        v = self.view
        with patch("core.ocr.recognize_image", return_value="example") as recognize, \
             patch.object(tr, "urlopen") as http:
            self.app.clipboard().setImage(self.image)
            QTest.keyClick(v.input, Qt.Key_V, Qt.ControlModifier)
            self.wait_for_job()
            self.assertTrue(recognize.call_args.args[0].startswith(b"\x89PNG"))
            self.assertEqual(v.input.toPlainText(), "example")
            self.assertTrue(v.preview.isVisible())
            self.assertFalse(self.page.can_release())
            v._clear()
            self.assertTrue(self.page.can_release())
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(self.path)])
            self.app.clipboard().setMimeData(mime)
            QTest.keyClick(v.output, Qt.Key_V, Qt.ControlModifier)
            self.wait_for_job()
            self.assertEqual(v.image_name.fullText(), Path(self.path).name)
            with patch("ui.tools.ocr_view.QFileDialog.getOpenFileName", return_value=(self.path, "")):
                v.choose_btn.click()
                self.wait_for_job()
            self.assertEqual(recognize.call_count, 3)
            http.assert_not_called()

    def test_error_and_cancel_leave_draft_intact(self):
        v = self.view
        v.input.setPlainText("draft")
        self.app.clipboard().setImage(self.image)
        with patch("core.ocr.recognize_image", side_effect=RuntimeError("识别失败")):
            v.paste_btn.click()
            self.wait_for_job()
        self.assertIn("识别失败", v.status.text())
        self.assertEqual(v.input.toPlainText(), "draft")
        with patch.object(tr, "_request", return_value=tr.Translation("草稿", "en")):
            v.run_btn.click()
            v.stop_btn.click()
            self.wait_for_job()
        self.assertFalse(v.output.toPlainText())
        self.assertTrue(v.run_btn.isEnabled())
        self.assertIn("取消", v.status.text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
