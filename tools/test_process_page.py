"""进程页离屏回归测试，只使用模拟快照，不触碰真实进程和用户设置。"""
import os
import sys
import time
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
from PySide6.QtCore import Qt, QEvent, QThread
from PySide6.QtTest import QTest, QSignalSpy
from PySide6.QtWidgets import QApplication

from core import processes
from core.processes import ProcessRow
from core.process_traffic import Snapshot, Traffic
from ui.process_page import ProcessPage, COL_CPU, COL_MEM, COL_NAME, ROLE_VALUE


class ProcessTests(unittest.TestCase):
    def test_paths_in_same_snapshot(self):
        def fake_process(pid, memory, cpu, path):
            return SimpleNamespace(info=dict(pid=pid, name="test", exe=path, cpu_percent=cpu,
                                             memory_info=SimpleNamespace(rss=memory)))

        samples = [fake_process(4, 1024, 20, "system"), fake_process(12, 2048, 8, "foo.exe"),
                   fake_process(13, 512, 4, None)]
        with patch.object(processes.psutil, "process_iter", return_value=samples) as iterator, \
             patch.object(processes.psutil, "Process") as reopened, \
             patch.object(processes.psutil, "cpu_count", return_value=4):
            rows = processes.list_processes(limit=None, include_path=True)
            self.assertIn("exe", iterator.call_args.args[0])
            reopened.assert_not_called()
            self.assertEqual([(r.pid, r.path) for r in rows], [(12, "foo.exe"), (4, ""), (13, "")])
            self.assertEqual(rows[0].cpu_percent, 2.0)
            self.assertEqual(rows[0].memory_str, "2.0 KB")
            top = processes.list_processes(sort_by="cpu", limit=1)
            self.assertNotIn("exe", iterator.call_args.args[0])
            self.assertEqual([r.pid for r in top], [4])


class ProcessPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.rows = [
            ProcessRow(12, "Beta.exe", 1.0, 512, "512 B", r"C:\Apps\Beta.exe"),
            ProcessRow(45, "alpha.exe", 3.0, 100, "100 B", r"D:\工具\alpha.exe"),
            ProcessRow(0, "System Idle Process", 96.0, 0, "0 B"),
        ]
        collector = patch("ui.process_page._collect", return_value=dict(rows=self.rows, mem_total=1024))
        self.collect = collector.start()
        self.addCleanup(collector.stop)
        self.page = ProcessPage()
        self.page.resize(1050, 700)
        self.page._icon_provider = MagicMock()
        self.page._icon_provider.icon.return_value = self.page._fallback_icon
        self.model = self.page.table.model()
        self.page.show()
        self.wait_worker()

    def wait_worker(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.page._worker is None and not any(w.isRunning() for w in self.page.findChildren(QThread)):
                break
            QTest.qWait(10)
        self.assertIsNone(self.page._worker)
        self.app.processEvents()

    def tearDown(self):
        self.page.hide()
        self.wait_worker()
        self.page.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_columns_and_sort_controls(self):
        self.assertEqual(self.model.index(0, COL_CPU).data(), "1.0%")
        self.assertEqual(self.model.index(0, COL_MEM).data(ROLE_VALUE), 50)
        self.assertEqual(self.model.index(0, COL_NAME).data(Qt.ToolTipRole), self.rows[0].path)
        self.assertEqual(self.page.c_cpu.value._value, "4")
        for key, expected in (("cpu", [45, 12, 0]), ("name", [45, 12, 0]), ("memory", [12, 45, 0])):
            QTest.mouseClick(self.page.seg.widget(key), Qt.LeftButton)
            self.assertEqual(self.page._sort, key)
            self.assertEqual([r.pid for r in self.model.rows], expected)

    def test_filter_search_shortcut_and_clear(self):
        search = self.page.search
        search.setText("工具")
        QTest.keyClick(search, Qt.Key_Return)
        self.assertEqual(self.model.rows, [self.rows[1]])
        self.assertFalse(self.page._filter_timer.isActive())
        self.page.table.setFocus()
        QTest.keyClick(self.page.table, Qt.Key_F, Qt.ControlModifier)
        self.assertTrue(search.hasFocus())
        self.assertEqual(search.selectedText(), "工具")
        search.setText("BETA")
        QTest.mouseClick(search.searchButton, Qt.LeftButton)
        self.assertEqual(self.model.rows, [self.rows[0]])
        search.setText("45")
        QTest.qWait(200)
        self.assertEqual(self.model.rows, [self.rows[1]])
        search.setText("missing")
        QTest.keyClick(search, Qt.Key_Return)
        self.assertTrue(self.page.overlay.isVisible())
        search.clear()
        self.assertFalse(self.page.overlay.isVisible())
        self.assertEqual(self.model.rowCount(), 3)

    def test_narrow_view_does_not_clip_search_or_refresh(self):
        self.page.resize(714, 650)
        self.page.search.setText("未找到的长路径" * 50)
        QTest.keyClick(self.page.search, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.page.horizontalScrollBar().maximum(), 0)
        self.assertLess(self.page.search.geometry().right(), self.page.seg.geometry().left())
        self.assertTrue(self.page.view.rect().contains(self.page.refresh_btn.geometry()))
        self.assertFalse(self.page.interval_label.isVisible())
        self.page.resize(1100, 750)
        self.assertTrue(self.page.interval_label.isVisible())

    def test_context_menu_keeps_original_pid_across_refresh(self):
        pos = self.page.table.visualRect(self.model.index(0, COL_NAME)).center()
        with patch("ui.process_page.RoundMenu.exec", autospec=True) as show, \
             patch.object(self.page, "_copy") as copy:
            self.page._show_menu(pos)
            menu = show.call_args.args[0]
            self.page._on_loaded({"rows": self.rows[1:]})
            action = next(a for a in menu.menuActions() if a.text() == "复制 PID")
            action.trigger()
            copy.assert_called_once_with("12", "PID")
            menu.close()

    def test_virtual_rows_selection_and_scroll(self):
        rows = [ProcessRow(i, f"process{i}", 0, 1024, "1 KB", rf"C:\app{i}.exe")
                for i in range(500, 1000)]
        self.page._icon_provider.icon.reset_mock()
        self.page._on_loaded({"rows": rows})
        self.app.processEvents()
        self.page.table.grab()
        fetched = self.page._icon_provider.icon.call_count
        self.assertGreater(fetched, 0)
        self.assertLess(fetched, 50)
        self.page.table.selectRow(50)
        bar = self.page.table.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        scroll = bar.value()
        self.assertGreater(scroll, 0)
        resets = QSignalSpy(self.model.modelReset)
        self.page._on_loaded({"rows": list(rows)})
        self.assertEqual(resets.count(), 0)
        self.page._on_loaded({"rows": list(reversed(rows))})
        self.app.processEvents()
        self.assertEqual(self.page._selected_pid(), 550)
        self.assertEqual(bar.value(), scroll)
        self.page._on_loaded({"rows": self.rows})
        self.assertIsNone(self.page._selected_pid())

    def test_hide_cancels_search_and_warmup(self):
        self.assertEqual(self.collect.call_count, 1)
        self.assertEqual(self.page._timer.interval(), 900)
        self.page.search.setText("alpha")
        self.page.hide()
        self.assertFalse(self.page._timer.isActive())
        self.assertFalse(self.page._filter_timer.isActive())
        QTest.qWait(1050)
        self.assertEqual(self.collect.call_count, 1)
        self.page.show()
        self.wait_worker()
        self.assertEqual(self.model.rows, [self.rows[1]])
        self.assertEqual(self.collect.call_count, 2)
        self.assertEqual(self.page._timer.interval(), self.page.REFRESH_MS)

    def test_result_after_hide_skips_refresh(self):
        release = Event()

        def delayed_snapshot(session=None):
            release.wait(2)
            return {"rows": []}

        self.collect.side_effect = delayed_snapshot
        self.page.refresh()
        self.page.refresh()
        self.page.hide()
        release.set()
        self.wait_worker()
        self.assertEqual(self.collect.call_count, 2)
        self.assertEqual(self.model.rowCount(), 3)
        self.assertFalse(self.page._timer.isActive())

    @patch("ui.process_page.TrafficSession")
    def test_traffic_ranking_and_hide(self, factory):
        factory.assert_not_called()
        data = Snapshot(rates={12: Traffic(1024, 0, 100, 0), 45: Traffic(0, 900, 0, 500)},
                        totals=Traffic(1024, 900, 100, 500))
        self.collect.side_effect = lambda session=None: dict(rows=self.rows, session=session, traffic=data)
        self.page.resize(714, 680)
        QTest.mouseClick(self.page.traffic_btn, Qt.LeftButton)
        self.wait_worker()
        self.assertEqual(self.model.columnCount(), 5)
        self.assertEqual(self.model.index(0, 3).data(), "500 B/s")
        self.assertEqual(self.page.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.page.table.horizontalScrollBar().maximum(), 0)
        for key, first in (("download", 12), ("upload", 45), ("total", 12), ("speed", 45)):
            QTest.mouseClick(self.page.traffic_seg.widget(key), Qt.LeftButton)
            self.assertEqual(self.model.rows[0].pid, first)
        self.page.hide()
        self.wait_worker()
        factory.return_value.close.assert_called_once()
        self.assertIsNone(self.page._session)
        self.page.show()
        self.wait_worker()
        self.assertEqual(self.model.columnCount(), 4)
        self.assertEqual(self.model.index(0, COL_CPU).data(), "1.0%")
        factory.assert_called_once()

    @patch("ui.process_page.TrafficSession")
    def test_traffic_fallback_shows_counts_without_rates(self, factory):
        data = Snapshot(connections={45: 8}, note="权限不足，显示连接数")
        self.collect.side_effect = lambda session=None: dict(rows=self.rows, session=session, traffic=data)
        self.page.traffic_btn.click()
        self.wait_worker()
        self.assertEqual(self.model.columnCount(), 3)
        self.assertIn("权限不足", self.page.subtitle_label.text())
        self.assertEqual(self.model.index(0, 2).data(), "8")
        self.assertFalse(self.page.traffic_seg.isVisible())
        self.page.traffic_btn.click()
        self.wait_worker()
        factory.return_value.close.assert_called_once()
        self.assertEqual(self.model.columnCount(), 4)


if __name__ == "__main__":
    unittest.main()
