"""六个监控页的离屏交互测试。使用模拟进程、设备和网络数据，不执行系统变更。"""
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
scratch = tempfile.TemporaryDirectory(prefix="nebula-monitor-ui-")
os.environ["APPDATA"] = scratch.name

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from core.battery import BatteryInfo
from core.hardware import HardwareInfo
from core.processes import ProcessRow
from core.sys_stats import CpuStats, DiskStats, IoStats
from ui import network_page, process_page
from ui.battery_page import BatteryPage
from ui.hardware_page import HardwarePage
from ui.network_page import NetworkPage
from ui.overview_page import OverviewPage
from ui.process_page import ProcessPage
from ui.startup_page import StartupPage


class MonitorInteractions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def page(self, cls, width=920):
        page = cls()
        self.addCleanup(self.release, page)
        page.resize(width, 760)
        return page

    def release(self, page):
        page.hide()
        if hasattr(page, "shutdown"):
            page.shutdown()
        page.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_overview_disk_metric_and_curve_restart(self):
        page = self.page(OverviewPage)
        page.show()
        disk = DiskStats("disk", page._sys_drive, 100, 38, 62, 38)
        data = dict(cpu=CpuStats(percent=90), disks=[disk], io=IoStats(disk_read_bps=1048576))
        with patch.object(page, "_update_disks", wraps=page._update_disks) as render:
            page.update_data(data)
            page.update_data(dict(data, cpu=CpuStats(percent=12)))
            render.assert_called_once()
        self.assertEqual(page.k_disk.spark.last(), 38)
        self.assertEqual(page._cpu_peak, 90)
        with patch("ui.overview_page.notify"):
            page.reset_btn.click()
        self.assertEqual(page._cpu_peak, 12)
        self.assertEqual(list(page.m_cpu.chart._series[0].data), [12])

    def test_search_hardware_and_reuse_cards(self):
        page = self.page(HardwarePage)
        info = HardwareInfo("Demo", {"处理器": [("Example", "8 核")], "硬盘": [("SSD", "NVMe 512 GB")]})
        page._render(info)
        page.show()
        original = page.grid.widgets()
        page._render(info)
        self.assertEqual(original, page.grid.widgets())
        page.search.setText("cpu 8")
        self.assertEqual(page.grid.widgets(), original[:1])
        page.search.setText("missing")
        self.assertTrue(page.no_match.isVisible())
        page.search.clear()
        self.assertFalse(page.no_match.isVisible())
        self.assertEqual(page.grid.widgets(), original)
        page._render(HardwareInfo("Demo", {"硬盘": info.groups["硬盘"]}))
        self.assertEqual(len(page.grid.widgets()), 1)

    def test_battery_points_and_retry(self):
        page = self.page(BatteryPage)
        with patch.object(page, "_sample"):
            page.show()
        sample = BatteryInfo(True, percent=44, rate_mw=0)
        page._render(sample)
        page._render(replace(sample, percent=45))
        self.assertTrue(page.reset_trend.isEnabled())
        page.trend.setFocus()
        QTest.mouseMove(page.trend, QPoint(2, 20))
        page.trend.grab()
        page.reset_trend.click()
        self.assertEqual(len(page.trend.points), 1)
        self.assertEqual(page.trend.points[0][1], 45)
        self.assertEqual(page.trend_delta.text(), "")
        page.timer.stop()
        page._failed("mock")
        self.assertTrue(page.timer.isActive())
        self.assertIn("上次", page.status.text())

    def test_startup_reuses_rows_and_resets_filters(self):
        page = self.page(StartupPage)
        with patch.object(page, "refresh"):
            page.show()
        page._admin = False
        page.loaded([
            dict(name="Example", scope="所有用户", command="Example.exe", target="Example.exe", exists=False),
            dict(name="Editor", scope="当前用户", command="Editor.exe", target="Editor.exe", exists=False)
        ])
        original = page._row_widgets[:]
        self.assertFalse(original[0].switch.isEnabled())
        page.search.setText("editor 当前")
        self.assertEqual(page._visible_rows(), page.rows[1:])
        self.assertTrue(original[0].switch.isEnabled())
        page.search.setText("no matches")
        self.assertTrue(page.clear_filters.isVisible())
        page.clear_filters.click()
        self.assertEqual(page._row_widgets, original)
        self.assertEqual(page._visible_rows(), page.rows)

    def test_network_reuses_connection_cells_and_filter(self):
        page = self.page(NetworkPage)
        with patch.object(page, "refresh"), patch.object(page, "refresh_connections"):
            page.show()
            page.show_section("links")
        rows = [["app.exe", "9", "TCP", "127.0.0.1:80", "—", "LISTEN"],
                ["other.exe", "8", "UDP", "127.0.0.1:123", "—", "NONE"]]
        page._show_connections(rows)
        page.connections.selectRow(0)
        with patch.object(network_page, "set_cell", wraps=network_page.set_cell) as cell:
            page._show_connections(rows)
            cell.assert_not_called()
            page._show_connections([rows[0], [*rows[1][:3], "127.0.0.1:432", "—", "NONE"]])
            self.assertEqual(cell.call_count, 6)
        self.assertEqual(page._selected_link(), rows[0])
        page.search.setText("APP 监听 80")
        self.assertEqual(page.filtered, [rows[0]])
        page.search.setText("unmatched")
        self.assertTrue(page.clear_filters.isVisible())
        page.clear_filters.click()
        self.assertEqual(len(page.filtered), 2)
        with patch.object(page, "refresh_connections") as reload:
            page.refresh()
            reload.assert_called_once()

    def test_network_gap_resets_display_and_copy_excludes_mac(self):
        page = self.page(NetworkPage)
        with patch.object(page, "refresh"):
            page.show()
        page.sampler = Mock(gap=False, interval=1, started=None)
        row = dict(name="WLAN", ipv4=["192.0.2.5"], ipv6=[], mac="secret", kind="WLAN",
                   received=123, sent=321, up=200, down=100, active=True, speed=100, virtual=False)
        page._show_adapters([row])
        self.assertEqual(page._addresses(), ["WLAN  192.0.2.5"])
        self.assertEqual(page.chart.last(), 100)
        page.sampler.gap = True
        page._show_adapters([row])
        self.assertIsNone(page.chart.last())
        self.assertEqual(page.tile_down.value._value, "0")

    def test_process_stable_rows_search_and_pid_reuse(self):
        page = self.page(ProcessPage)
        with patch.object(page, "refresh"):
            page.show()
        row = ProcessRow(3, "editor.exe", 9, 512, "512 B", started=1)
        page._on_loaded(dict(rows=[row, replace(row, pid=31)]))
        page.table.selectRow(0)
        resets = QSignalSpy(page._model.modelReset)
        page._on_loaded(dict(rows=[replace(row, cpu_percent=12), replace(row, pid=31)]))
        self.assertEqual(resets.count(), 0)
        self.assertEqual(page._selected_pid(), 3)
        page.search.setText("editor pid:3")
        page._apply_filter()
        self.assertEqual(page._model.rowCount(), 1)
        page._on_loaded(dict(rows=[replace(row, started=2)]))
        self.assertIsNone(page._selected_pid())
        page._escape()
        self.assertFalse(page.search.text())

    def test_process_details_survive_restricted_fields(self):
        with patch.object(process_page.psutil, "Process") as process:
            fake = process.return_value
            fake.create_time.return_value = 1700000000
            fake.name.return_value = "example.exe"
            fake.exe.side_effect = process_page.psutil.AccessDenied(42)
            fake.cmdline.return_value = ["example.exe"]
            fake.memory_info.return_value.rss = 4096
            details = process_page._read_details(42, 1700000000)
            self.assertIn("example.exe", details)
            self.assertIn("权限不足", details)
            self.assertIn("4.0 KB", details)

    def test_reused_process_is_protected(self):
        with patch.object(process_page.psutil, "Process") as process:
            process.return_value.create_time.return_value = 12
            self.assertEqual(process_page._terminate(12, "editor.exe", 3)[0], "warning")
            process.return_value.terminate.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
