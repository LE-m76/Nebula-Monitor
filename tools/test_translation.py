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
os.environ["LOCALAPPDATA"] = scratch.name

from PySide6.QtCore import QEvent, QMimeData, Qt, QUrl
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import translation as tr
from ui.utilities_page import UtilitiesPage


def reply(**kwargs):
    return io.BytesIO(json.dumps(kwargs).encode())


class TranslationTests(unittest.TestCase):
    def test_pack_request_identifies_app_and_recovers_from_short_read(self):
        from core import offline_translation as offline
        from core.updates import VERSION
        for resumed in (True, False):
            first = io.BytesIO(b"abc")
            first.status = 200
            second = io.BytesIO(b"def" if resumed else b"abcdef")
            second.status = 206 if resumed else 200
            second.headers = {"Content-Range": "bytes 3-5/6"}
            with tempfile.TemporaryDirectory() as tmp, patch.object(offline.time, "sleep"), \
                    patch.object(offline, "urlopen", side_effect=[first, second]) as open_url:
                dest = Path(tmp) / "pack"
                offline._download("https://argos-net.com/test", dest, 6, None, None)
                self.assertEqual(dest.read_bytes(), b"abcdef")
                self.assertEqual(open_url.call_args_list[0].args[0].get_header("User-agent"),
                                 "Nebula-Monitor/" + VERSION)
                self.assertEqual(open_url.call_args.args[0].get_header("Range"), "bytes=3-")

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

    def test_libre_service_and_private_key(self):
        with patch.object(tr, "build_opener") as build:
            build.return_value.open.return_value = reply(
                translatedText="你好", detectedLanguage={"language": "en"})
            result = tr.translate("Hello", "auto", "zh-CN", engine="libre",
                                  endpoint="http://127.0.0.1:5000/translate/", api_key="test-key")
            self.assertEqual(result, tr.Translation("你好", "en"))
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:5000/translate")
            self.assertEqual(json.loads(request.data), dict(q="Hello", source="auto", target="zh",
                                                            format="text", api_key="test-key"))
            for url in ("http://example.org", "https://name:pass@example.org", "https://example.org?key=test",
                        "file:///C:/test", "http://localhost:99999"):
                with self.assertRaises(ValueError):
                    tr.translate("Hello", "en", "zh-CN", engine="libre", endpoint=url)
            self.assertEqual(build.call_count, 1)

    def test_offline_does_not_fall_back_to_a_network_engine(self):
        from core import offline_translation as offline
        with patch.object(tr, "_request") as mymemory, patch.object(tr, "_libre") as libre:
            with self.assertRaisesRegex(ValueError, "语言包"):
                tr.translate("Hello", "auto", "zh-CN", engine="offline")
            with self.assertRaises(ValueError):
                tr.translate("hola", "es", "zh-CN", engine="offline")
            with self.assertRaises(ValueError):
                tr.translate("hello", "en", "zh-CN", engine="unknown")
            mymemory.assert_not_called()
            libre.assert_not_called()
        broken = Path(scratch.name) / "truncated.argosmodel"
        broken.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            offline.install("en_zh", archive=broken)
        self.assertFalse(offline.installed("en_zh"))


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

    def test_engine_switch_retains_source_and_clears_translation(self):
        from core.config import CONFIG_PATH
        v = self.view
        v.input.setPlainText("今天好。")
        v.output.setPlainText("previous")
        self.addCleanup(v.engine.setCurrentIndex, v.engine.findData("mymemory"))
        v.engine.setCurrentIndex(v.engine.findData("offline"))
        self.assertFalse(v.output.toPlainText())
        self.assertEqual(v.input.toPlainText(), "今天好。")
        self.assertIn("本机", v.privacy.label.text())
        with patch("core.offline_translation.translate_local", return_value=("Good day.", "zh-CN")) as local:
            v.run_btn.click()
            self.wait_for_job()
            self.assertEqual(local.call_args.args[2], "en")
        self.assertEqual(v.output.toPlainText(), "Good day.")
        saved = json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8"))
        self.assertEqual(saved["translation_engine"], "offline")
        self.assertEqual(saved["translation_target"], "en")
        self.assertNotIn("今天好", str(saved))


if __name__ == "__main__":
    unittest.main(verbosity=2)
