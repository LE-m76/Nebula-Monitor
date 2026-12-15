"""离屏回归。屏幕、剪贴板、OCR 和联网请求均使用测试数据。"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
scratch = tempfile.TemporaryDirectory(prefix="nebula-capture-")
os.environ["APPDATA"] = scratch.name
os.environ["LOCALAPPDATA"] = scratch.name

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRect, QSize, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from core import translation
from ui.screen_capture import ScreenCapture, _pixel_rect
from ui.utilities_page import UtilitiesPage


def wait_until(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError("等待界面响应超时")


def select_area(overlay):
    # 从右下角反向框选。
    QTest.mousePress(overlay, Qt.LeftButton, pos=QPoint(230, 140))
    QTest.mouseMove(overlay, QPoint(30, 40))
    QTest.mouseRelease(overlay, Qt.LeftButton, pos=QPoint(30, 40))


class ScreenCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == "offscreen"
        cls.page = UtilitiesPage()
        cls.page.resize(1080, 720)
        cls.page.show()
        cls.image = QImage(1200, 900, QImage.Format_RGB32)
        cls.image.fill(Qt.white)
        with QPainter(cls.image) as p:
            p.fillRect(QRect(45, 60, 300, 150), Qt.red)
        cls.path = str(Path(scratch.name) / "离线 示例.png")
        assert cls.image.save(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.app.clipboard().clear()
        cls.page.shutdown()
        cls.page.close()
        cls.page.deleteLater()
        cls.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def setUp(self):
        self.page.show()
        self.page.open_tool("translate")
        self.view = self.page.current_panel
        self.view._clear()
        self.app.processEvents()
        self.app.clipboard().clear()
        self.snapshots = self.enterContext(patch("ui.screen_capture._snapshots", return_value=[
            (None, QRect(-800, 0, 800, 600), self.image),
            (None, QRect(0, 0, 1200, 900), self.image),
        ]))
        self.ocr = self.enterContext(patch("core.ocr.recognize_image", return_value="Data center"))
        self.http = self.enterContext(patch("core.translation._request",
                                            return_value=translation.Translation("数据中心", "en")))

    def tearDown(self):
        if ScreenCapture._current is not None:
            ScreenCapture._current.cancel()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_pixel_mapping_for_fractional_scale(self):
        image = QImage(1000, 750, QImage.Format_RGB32)
        bounds = QRect(-800, -600, 800, 600)
        self.assertEqual(_pixel_rect(QRect(-720, -580, 160, 80), bounds, image), QRect(100, 25, 200, 100))
        self.assertEqual(_pixel_rect(QRect(-40, -80, 80, 180), bounds, image), QRect(950, 650, 50, 100))

    def test_global_shortcut_keeps_window_state_and_cancels(self):
        controller = ScreenCapture(self.page)
        cancellations = []
        controller.cancelled.connect(lambda: cancellations.append(True))
        controller.captured.connect(self.view.translate_image)
        for visible in (False, True):
            self.page.setVisible(visible)
            self.assertTrue(controller.start())
            self.assertFalse(controller.start())
            wait_until(lambda: controller._overlays)
            self.assertEqual(self.page.isVisible(), visible)
            overlay = controller._overlays[0]
            select_area(overlay)
            QTest.keyClick(overlay, Qt.Key_Escape)
            self.assertFalse(controller.active)
            self.assertEqual(self.page.isVisible(), visible)
        self.assertEqual(len(cancellations), 2)
        self.ocr.assert_not_called()
        self.http.assert_not_called()

    def test_confirmation_then_translate_only_the_crop(self):
        v = self.view
        v.capture_btn.click()
        self.assertFalse(self.page.isVisible())
        self.assertFalse(self.page.can_release())
        wait_until(lambda: v.capture._overlays)
        self.assertEqual(len(v.capture._overlays), 2)
        overlay = v.capture._overlays[0]
        QTest.keyClick(overlay, Qt.Key_Return)
        select_area(overlay)
        self.assertTrue(overlay.bar.isVisible())
        self.assertIn("MyMemory", overlay.bar.findChild(QLabel).text())
        self.ocr.assert_not_called()
        self.http.assert_not_called()
        QTest.keyClick(overlay, Qt.Key_Return)
        self.assertTrue(self.page.isVisible())
        self.assertFalse(v.capture.active)
        wait_until(lambda: not v._tasks and not v._operation)
        self.ocr.assert_called_once()
        crop = QImage.fromData(self.ocr.call_args.args[0])
        self.assertEqual(crop.size(), QSize(300, 150))
        self.assertEqual(crop.pixelColor(0, 0), Qt.red)
        self.assertEqual(crop.pixelColor(299, 149), Qt.red)
        self.http.assert_called_once_with("Data center", "auto", "zh-CN")
        self.assertEqual(v.output.toPlainText(), "数据中心")

    def test_no_upload_on_failed_or_cancelled_recognition(self):
        v = self.view
        v.input.setPlainText("旧草稿")
        self.ocr.side_effect = RuntimeError("识别失败")
        self.assertTrue(v.translate_image(self.image))
        wait_until(lambda: not v._operation)
        self.assertIn("识别失败", v.status.text())
        self.ocr.side_effect = None
        v.translate_image(self.image)
        v.stop_btn.click()
        wait_until(lambda: not v._operation)
        self.assertEqual(v.input.toPlainText(), "旧草稿")
        self.http.assert_not_called()

    def test_restore_on_capture_failure_or_early_cancel(self):
        v = self.view
        v.capture_btn.click()
        v.capture.cancel()
        self.assertTrue(self.page.isVisible())
        self.snapshots.assert_not_called()
        self.snapshots.return_value = []
        v.capture_btn.click()
        wait_until(lambda: not v.capture.active)
        self.assertTrue(self.page.isVisible())
        self.assertIn("无法截取屏幕", v.status.text())
        self.ocr.assert_not_called()

    def test_local_ocr_capture_paste_drop_and_copy(self):
        self.page.open_tool("ocr")
        v = self.page.current_panel
        v.capture_btn.click()
        wait_until(lambda: v.capture._overlays)
        overlay = v.capture._overlays[1]
        select_area(overlay)
        self.assertNotIn("MyMemory", overlay.bar.findChild(QLabel).text())
        overlay.confirm_btn.click()
        wait_until(lambda: not v._operation)
        self.assertEqual(QImage.fromData(self.ocr.call_args.args[0]).size(), QSize(200, 100))
        self.assertEqual(v.input.toPlainText(), "Data center")
        v.input.setPlainText("校对完成")
        v.copy_btn.click()
        self.assertEqual(self.app.clipboard().text(), "校对完成")
        self.app.clipboard().setImage(self.image)
        QTest.keyClick(v.input, Qt.Key_V, Qt.ControlModifier)
        wait_until(lambda: not v._operation)
        self.assertEqual(v.image_name.fullText(), "剪贴板图片")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.path)])
        args = (QPointF(8, 8), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        for event in (QDragEnterEvent(*args), QDropEvent(*args)):
            QApplication.sendEvent(v.input.viewport(), event)
            self.assertTrue(event.isAccepted())
        wait_until(lambda: not v._operation)
        self.assertEqual(v.image_name.fullText(), Path(self.path).name)
        self.assertTrue(v.recognize_image(self.image))
        wait_until(lambda: not v._operation)
        self.assertEqual(self.ocr.call_count, 4)
        self.http.assert_not_called()
        v._clear()


if __name__ == "__main__":
    unittest.main(verbosity=2)
