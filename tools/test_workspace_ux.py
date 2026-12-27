"""离屏交互回归，使用临时设置目录与合成数据。"""
import os
import sys
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
scratch = tempfile.TemporaryDirectory(prefix="nebula-test-ux-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = os.path.join(os.getenv("WINDIR", ""), "Fonts")
os.environ["APPDATA"] = scratch.name

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from core import disk_cleaner, space_scan
from ui.clean_page import CleanPage, MessageBox
from ui.history_chart import TimeChart
from ui.main_window import PAGES
from ui.storage_page import StoragePage
from ui.utilities_page import UtilitiesPage
from ui.workspace import QuickJump
from workers.poller import StatsPoller

app = QApplication([])
app.setQuitOnLastWindowClosed(False)
errors = []
original = sys.excepthook


def trap(kind, value, trace):
    errors.append(value)
    original(kind, value, trace)


sys.excepthook = trap


def wait_until(condition, timeout=10):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.005)
    app.processEvents()
    assert condition(), "worker timed out"


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        errors.clear()
        temp = tempfile.TemporaryDirectory(dir=scratch.name)
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def render(self, page):
        page.resize(940, 690)
        page.show()
        app.processEvents()
        def close():
            page.hide()
            if hasattr(page, "shutdown"):
                page.shutdown()
            page.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.addCleanup(close)

    def tearDown(self):
        self.assertFalse(errors, errors)

    def save(self, widget, name):
        if dest := os.getenv("NEBULA_UX_SHOTS"):
            widget.grab().save(str(Path(dest) / (name + ".png")))

    def test_quick_jump_scopes(self):
        host = QWidget()
        self.render(host)
        dialog = QuickJump(host, PAGES)
        dialog.show()
        dialog.scope.setCurrentItem("pages")
        self.assertEqual(dialog.results.count(), len(PAGES))
        dialog.scope.setCurrentItem("tools")
        dialog.search.setText("OCR")
        self.assertGreater(dialog.results.count(), 0)
        self.assertLess(dialog.results.count(), 5)
        QTest.qWait(260)
        self.save(host, "jump")
        dialog.reject()

    def test_scan_navigation_and_scope(self):
        (self.path / "folder" / "deep").mkdir(parents=True)
        (self.path / "folder" / "deep" / "file.txt").write_bytes(b"test")
        with patch("ui.storage_page.list_drives", return_value=[]):
            page = StoragePage()
            self.render(page)
            wait_until(lambda: not page._tasks)
        with patch("ui.storage_page.scan", side_effect=lambda path, state: space_scan.scan(path, state, max_depth=1)):
            page.start_scan(str(self.path))
            wait_until(lambda: not page._tasks)
        self.assertEqual(page._current.size, 4)
        self.save(page, "storage-results")
        page._folder_activated(page.folder_list._rows[0])
        wait_until(lambda: not page._tasks)
        self.assertEqual(page._current.name, "folder")
        self.assertEqual(page.file_list._rows[0]["title"], "file.txt")
        page.scope.setCurrentItem("files")
        self.assertTrue(page.folder_card.isHidden())
        page.go_back()
        self.assertIs(page._current, page._result.root)
        self.assertEqual(page.horizontalScrollBar().maximum(), 0)

    def test_clean_selection_and_preview(self):
        (self.path / "a.tmp").write_bytes(b"abc")
        targets = [disk_cleaner._measure(disk_cleaner.CleanTarget(key, label, "测试缓存",
                   [str(self.path)], "测试详情", risk=risk, removable=remove))
                   for key,label,risk,remove in (("safe", "缩略图缓存", "safe", True),
                   ("caution", "崩溃转储与错误报告", "caution", True), ("old", "系统备份", "irreversible", False))]
        page = CleanPage()
        page._scanned = True
        page._apply_scan(targets)
        self.render(page)
        page._select_safe()
        self.assertEqual([t.key for t in page._selected()], ["safe"])
        page._toggle_all()
        self.assertEqual(len(page._selected()), 2)
        page.ensureWidgetVisible(page._rows[0])
        self.save(page, "clean-sample")

        def preview(box):
            box.show()
            QTest.qWait(250)
            self.save(page, "clean-preview")
            self.assertTrue(box.isVisible())
            box.hide()
            return False
        with patch.object(MessageBox, "exec", preview):
            page._rows[0]._details()
        self.assertTrue((self.path / "a.tmp").exists())

    def test_tools_preserve_draft_and_batch_import(self):
        hub = UtilitiesPage()
        self.render(hub)
        hub.open_tool("ocr")
        hub.current_panel.input.setPlainText("Example")
        hub.current_panel.translate_btn.click()
        self.assertEqual(hub.open_tool_key, "translate")
        self.assertEqual(hub.current_panel.input.toPlainText(), "Example")
        hub.header.favorite.click()
        self.assertIn("translate", hub.favorites)
        hub.header.switcher.setCurrentIndex(hub.header.switcher.findData("convert"))
        panel = hub.current_panel
        self.assertEqual(hub.open_tool_key, "convert")
        img = QImage(10, 10, QImage.Format_RGB32)
        img.fill(Qt.blue)
        for i in range(122):
            img.save(str(self.path / f"{i}.png"))
        panel._add_paths([str(self.path), str(self.path / "3.png")])
        wait_until(lambda: not panel._collecting and not panel._workers)
        self.assertEqual(panel.table.rowCount(), 122)
        self.assertNotIn("convert", hub._active_jobs)
        self.assertIsNone(panel.table.cellWidget(2, 4))
        panel._cell_clicked(2, 4)
        self.assertEqual(panel.table.rowCount(), 121)
        self.assertEqual(len(list(self.path.glob("*.png"))), 122)
        panel._clear()
        hub.open_tool("translate")
        self.assertEqual(hub.current_panel.input.toPlainText(), "Example")
        hub.show_catalog()
        hub._toggle_favorite("translate")
        self.assertNotIn("translate", hub.favorite_tiles)
        self.assertGreaterEqual(hub.release_idle_tools(time.monotonic() + 300, 90), 1)
        self.assertNotIn("convert", hub.panels)
        self.assertIn("translate", hub.panels)
        self.assertIn("ocr", hub.panels)
        self.assertEqual(hub.panels["translate"].input.toPlainText(), "Example")

    def test_history_navigation_and_cache(self):
        chart = TimeChart()
        chart.add_series("CPU", "CHART_CPU")
        chart.set_data([100, 115, 130], [[3, 8, 5]])
        self.render(chart)
        with patch.object(chart, "_gap_limit", side_effect=AssertionError("repeated data scan")):
            QTest.keyClick(chart, Qt.Key_End)
            self.assertEqual(chart._hover, 2)
            QTest.keyClick(chart, Qt.Key_Left)
            self.assertEqual(chart._hover, 1)
            self.assertFalse(chart.grab().isNull())

    def test_background_sampling(self):
        poller = StatsPoller()
        with patch("workers.poller.sys_stats") as stats, patch("workers.poller.gpu_stats") as gpu:
            data = poller._collect(0, True)
            self.assertTrue(data["lightweight"])
            self.assertIsNone(data["gpu"])
            stats.collect_cpu.assert_called_once_with(detailed=False)
            gpu.collect_gpu.assert_not_called()
            stats.collect_system_info.assert_not_called()
            poller.pause_hidden_pages = False
            self.assertFalse(poller._collect(0, True)["lightweight"])
            stats.collect_cpu.assert_called_with(detailed=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
