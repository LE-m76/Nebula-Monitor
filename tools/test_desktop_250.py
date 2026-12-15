"""功能集成回归。只读写 Qt 离屏剪贴板，不获取真实屏幕或注册真实系统快捷键。"""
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
scratch = tempfile.TemporaryDirectory(prefix="nebula-desktop-test-")
os.environ["APPDATA"] = scratch.name
os.environ["LOCALAPPDATA"] = scratch.name

from PySide6.QtCore import Qt, QEvent, QMimeData, QRect, QPoint, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from core import config, translation
from core.sys_stats import CpuStats, IoStats
from ui.bluetooth_monitor import BluetoothMonitor
from ui.floating_layout import LayoutDialog
from ui.main_window import MainWindow
from ui.tools.clipboard_view import ClipboardHistory


def wait_for(fn):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        QTest.qWait(15)
        if fn():
            return
    raise AssertionError("等待操作完成超时")


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == "offscreen"
        cls.app.setQuitOnLastWindowClosed(False)
        cls.cb = cls.app.clipboard()
        cls.image = QImage(700, 480, QImage.Format_RGB32)
        cls.image.fill(Qt.white)
        cfg = config.get_settings()
        cfg.theme_mode = "light"
        cfg.last_route = "tools"
        cls.win = MainWindow()
        cls.win.poller.stop()
        cls.win.poller.wait(3000)
        cls.win.resize(960, 580)
        cls.win.show()
        cls.hub = cls.win.page("tools")
        QTest.qWait(350)

    @classmethod
    def tearDownClass(cls):
        cls.cb.clear()
        cls.win._quit()
        wait_for(lambda: cls.win._quitting)
        cls.win.deleteLater()
        cls.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def setUp(self):
        self.win._show_window()
        self.win.goto("tools")
        self.hub.show_catalog()
        self.cb.clear()
        QTest.qWait(80)

    def test_clipboard_privacy_history_and_capacity(self):
        history = ClipboardHistory(self.win)
        self.addCleanup(history.enable, False)
        self.cb.setText("before")
        history.enable(True)
        self.assertFalse(history.entries)
        mime = QMimeData()
        mime.setText("secret")
        mime.setData('application/x-qt-windows-mime;value="CanIncludeInClipboardHistory"', bytes(4))
        self.cb.setMimeData(mime)
        self.assertFalse(history.entries)
        self.cb.setText("example")
        history.entries[0].favorite = True
        self.cb.setText("example")
        self.assertEqual(len(history.entries), 1)
        history.MAX_ITEMS = 2
        self.cb.setText("old")
        self.cb.setText("new")
        self.assertEqual([e.value for e in history.entries], ["new", "example"])
        history.entries[0].favorite = True
        self.cb.setText("no capacity")
        self.assertEqual([e.value for e in history.entries], ["new", "example"])
        history.clear()
        self.cb.setImage(self.image)
        history.copy(history.entries[0])
        self.assertEqual(len(history.entries), 1)
        self.assertEqual(self.cb.image(), self.image)
        history.enable(False)
        self.cb.setText("after")
        self.assertTrue(history.entries[0].image)
        history.clear()
        self.assertEqual(self.cb.text(), "after")

    def test_clipboard_filter_and_handoff(self):
        self.hub.open_tool("clipboard")
        v = self.hub.current_panel
        self.assertFalse(v.record.isChecked())
        self.cb.setText("example")
        v.capture.click()
        v.favorite.click()
        v.record.setChecked(True)
        self.addCleanup(v.record.setChecked, False)
        self.hub.show_catalog()
        self.cb.setImage(self.image)
        self.hub.open_tool("clipboard")
        self.assertEqual(v.list.count(), 2)
        self.assertTrue(v.current.image)
        v.filters.setCurrentIndex(3)
        self.assertEqual(v.list.count(), 1)
        self.assertEqual(v.text.toPlainText(), "example")
        v.send.click()
        self.assertEqual(self.hub.open_tool_key, "translate")
        self.assertEqual(self.hub.current_panel.input.toPlainText(), "example")
        self.assertFalse(self.hub.current_panel.output.toPlainText())
        self.hub.open_tool("clipboard")
        v.filters.setCurrentIndex(2)
        with patch("core.ocr.recognize_image", return_value="screen") as recognize:
            v.send.click()
            self.assertEqual(self.hub.open_tool_key, "ocr")
            panel = self.hub.current_panel
            wait_for(lambda: not panel._operation)
            self.assertEqual(panel.input.toPlainText(), "screen")
            recognize.assert_called_once()
        self.hub.open_tool("clipboard")
        from qfluentwidgets import MessageBoxBase
        def confirm_clear():
            dialog = self.win.findChild(MessageBoxBase)
            if dialog:
                dialog.yesButton.click()
        QTimer.singleShot(350, confirm_clear)
        v.clear_btn.click()
        self.assertEqual(len(v.history.entries), 1)
        self.assertNotIn("example", Path(config.CONFIG_PATH).read_text("utf-8"))
        v.history.clear()

    def test_bluetooth_alert_recovery_and_unknown_devices(self):
        monitor = BluetoothMonitor(self.win)
        self.addCleanup(monitor.shutdown)
        notices = []
        monitor.alert.connect(notices.append)
        def update(level, connected=True):
            monitor._loaded([dict(name="耳机", address="A", battery=level, connected=connected)])
        update(50)
        monitor.configure(True, 20)
        update(None)
        update(0, None)
        update(12, False)
        self.assertFalse(notices)
        for level in (20, 19, 21, 20):
            update(level)
        self.assertEqual(notices, ["耳机 剩余 20%"])
        update(26)
        update(0)
        self.assertEqual(notices[-1], "耳机 剩余 0%")
        monitor.configure(False, 20)
        self.assertFalse(monitor.timer.isActive())
        update(30)
        update(5)
        self.assertEqual(len(notices), 2)

    def test_network_to_traffic(self):
        from core.process_traffic import Snapshot
        from ui.process_page import ProcessPage
        with patch("ui.process_page.TrafficSession") as factory, \
             patch("ui.process_page._collect", side_effect=lambda session=None:
                   dict(rows=[], session=session, traffic=Snapshot())):
            self.win.goto("network")
            network = self.win.page("network")
            network.traffic_btn.click()
            page = self.win.page("process")
            self.assertIsInstance(page, ProcessPage)
            self.assertIs(page._session, factory.return_value)
            wait_for(lambda: not page._worker)
            self.win.goto("tools")
            wait_for(lambda: factory.return_value.close.called)
            self.assertIsNone(page._session)

    def test_bluetooth_single_inflight_query(self):
        monitor = BluetoothMonitor(self.win)
        self.addCleanup(monitor.shutdown)
        with patch("core.windows_tools.bluetooth_devices", return_value=[]) as query:
            monitor.configure(True, 20)
            monitor.refresh()
            wait_for(lambda: not monitor.busy)
            self.assertEqual(query.call_count, 1)
            self.assertEqual(monitor.rows, [])
            monitor.configure(True, 15)
            self.assertEqual(query.call_count, 1)

    def test_floating_layout(self):
        cfg = config.Settings()
        dialog = LayoutDialog(cfg, self.win)
        self.addCleanup(dialog.deleteLater)
        for _, box, *_ in dialog.controls.values():
            box.setChecked(False)
        self.assertFalse(dialog.yesButton.isEnabled())
        dialog.controls["cpu"][1].setChecked(True)
        dialog.controls["disk"][1].setChecked(True)
        for _ in range(4):
            dialog.move_item("disk", -1)
        self.assertEqual(dialog.selected(), ["disk", "cpu"])
        self.win.toggle_floating()
        self.addCleanup(self.win.toggle_floating)
        floating = self.win.floating
        floating.apply_layout("compact", dialog.selected())
        floating.update_data(dict(cpu=CpuStats(percent=20), io=IoStats(disk_read_bps=38)))
        self.assertEqual([item[2] for item in floating._items], ["read", "write", "cpu"])
        self.assertEqual(floating._value("read"), 38)
        self.assertFalse(floating.grab().isNull())
        floating.apply_layout("detail", ["mem", "net", "cpu"])
        self.assertEqual([k for _, k in floating._metrics()], ["mem", "net", "cpu"])
        self.assertFalse(floating.grab().isNull())
        self.assertEqual(config.valid_metrics(["bad", "disk", "disk"]), ["disk"])
        with patch.object(LayoutDialog, "exec", return_value=True), \
                patch.object(LayoutDialog, "selected", return_value=["net", "disk"]), \
                patch.object(LayoutDialog, "layout_name", return_value="detail"):
            self.win.edit_floating_layout()
        self.assertEqual([k for _, k in floating._metrics()], ["net", "disk"])
        import json
        saved = json.loads(Path(config.CONFIG_PATH).read_text("utf-8"))
        self.assertEqual(saved["floating_metrics"], ["net", "disk"])
        self.assertEqual(saved["floating_layout"], "detail")

    def test_global_toggle_and_shortcut_route(self):
        win = self.win
        with patch("ui.capture_key.CaptureKey") as klass:
            win.cfg.capture_hotkey = True
            win._sync_capture_key()
            klass.return_value.register.assert_called_once()
            self.assertFalse(win._local_capture_key.isEnabled())
            win.cfg.capture_hotkey = False
            win._sync_capture_key()
            klass.return_value.release.assert_called_once()
            self.assertTrue(win._local_capture_key.isEnabled())
            win._global_capture_key = None
        with patch("ui.screen_capture._snapshots", return_value=[(None, QRect(0, 0, 700, 480), self.image)]), \
                patch("core.ocr.recognize_image", return_value="demo"), \
                patch("core.translation._request", return_value=translation.Translation("示例", "en")) as request:
            win.activateWindow()
            QTest.qWait(100)
            QTest.keyClick(win, Qt.Key_Q, Qt.ControlModifier | Qt.AltModifier)
            wait_for(lambda: win._capture and win._capture._overlays)
            win._capture.cancel()
            request.assert_not_called()
            win.goto("overview")
            QTest.qWait(300)
            win.hide()
            win.start_screen_translation()
            wait_for(lambda: win._capture._overlays)
            overlay = win._capture._overlays[0]
            QTest.mousePress(overlay, Qt.LeftButton, pos=QPoint(10, 20))
            QTest.mouseRelease(overlay, Qt.LeftButton, pos=QPoint(300, 180))
            QTest.keyClick(overlay, Qt.Key_Return)
            wait_for(lambda: self.hub.open_tool_key == "translate" and not self.hub.current_panel._operation)
            self.assertEqual(self.hub.current_panel.output.toPlainText(), "示例")
            self.assertTrue(win.isVisible())
            request.assert_called_once_with("demo", "auto", "zh-CN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
