"""硬件和电池页面回归。只使用模拟设备与离屏窗口，不访问实际剪贴板。"""
import json
import os
import sys
import time
import unittest
from concurrent.futures import CancelledError
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
from PySide6.QtCore import QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import battery, hardware
from ui.battery_page import BatteryPage
from ui.hardware_page import HardwarePage


class HardwareTests(unittest.TestCase):
    def test_hardware_summary_excludes_sensitive_properties(self):
        raw = {
            "system": [{"Manufacturer": "Demo", "Model": "Demo Air", "UserName": "PRIVATE"}],
            "boards": [{"Product": "A100", "SerialNumber": "PRIVATE"}],
            "bios": [{"SMBIOSBIOSVersion": "B2"}],
            "cpus": [{"Name": "Test CPU", "NumberOfCores": 4, "NumberOfLogicalProcessors": 8}],
            "graphics": [{"Name": "iGPU"}, {"Name": "dGPU", "DriverVersion": "1.2"}],
            "memory": [{"Capacity": 8 * 2**30, "SMBIOSMemoryType": 34, "Speed": 6000}],
            "disks": [{"FriendlyName": "Test disk", "HealthStatus": 0, "Size": 500000000000}],
            "monitors": [{"ManufacturerName": [65, 67, 77, 0], "UserFriendlyName": [76, 67, 68],
                          "SerialNumberID": "PRIVATE"}],
        }
        cancel = Event()
        with patch.object(hardware, "powershell", return_value=json.dumps(raw)) as query:
            info = hardware.read_hardware(cancel=cancel)
        self.assertIs(query.call_args.kwargs["cancel"], cancel)
        self.assertEqual(info.model, "Demo Air")
        self.assertEqual(len(info.groups["显卡"]), 2)
        summary = info.summary()
        for term in ("A100", "BIOS B2", "4 核", "8 线程", "8 GB", "DDR5", "6000 MT/s",
                     "500.0 GB", "健康", "LCD", "ACM"):
            self.assertIn(term, summary)
        self.assertNotIn("PRIVATE", summary)
        self.assertFalse(hardware._parse({}).summary())

    def test_live_battery_refresh_reuses_report_until_replacement(self):
        state = battery._State(present=1, discharging=1, tag=2, remaining=20000, maximum=40000,
                               rate=-10000, seconds=0xFFFFFFFF)
        with patch.object(battery, "_native", return_value=state), \
             patch("psutil.sensors_battery", return_value=None), \
             patch.object(battery, "powershell", return_value='{"full":40000,"design":50000,"cycles":42}') as query:
            initial = battery.read_battery()
            self.assertEqual(initial.health, 80)
            self.assertEqual(initial.percent, 50)
            self.assertEqual(initial.estimate, 7200)
            self.assertEqual(initial.cycles, 42)
            state.seconds = 6500
            state.remaining = 19600
            live = battery.read_battery(previous=initial)
            self.assertEqual(live.estimate, 6500)
            self.assertEqual(live.percent, 49)
            query.assert_called_once()
            state.tag = 3
            state.online, state.charging, state.discharging, state.rate = 1, 1, 0, 20400
            charging = battery.read_battery(previous=live)
            self.assertEqual(charging.estimate, 3600)
            self.assertEqual(query.call_count, 2)

    def test_missing_battery_and_cancel_do_not_launch_query(self):
        with patch.object(battery, "_native", return_value=battery._State(online=1)), \
             patch.object(battery, "powershell") as query:
            self.assertFalse(battery.read_battery().present)
            event = Event()
            event.set()
            with self.assertRaises(CancelledError):
                battery.read_battery(cancel=event)
            query.assert_not_called()

    def test_battery_missing_values_and_zero_charge(self):
        state = battery._State(present=1, discharging=1, remaining=0, maximum=40000,
                               rate=-2147483648, seconds=0xFFFFFFFF)
        with patch.object(battery, "_native", return_value=state), \
             patch("psutil.sensors_battery", return_value=None), \
             patch.object(battery, "powershell", side_effect=RuntimeError("mock unavailable")):
            info = battery.read_battery()
            self.assertEqual(info.percent, 0)
            self.assertIsNone(info.health)
            self.assertIsNone(info.rate_mw)
            self.assertIsNone(info.estimate)

    def test_basic_fallback(self):
        basic = NS(percent=31, power_plugged=False, secsleft=1350)
        with patch.object(battery, "_native", return_value=None), \
             patch("psutil.sensors_battery", return_value=basic), \
             patch.object(battery, "powershell", return_value="{}"):
            info = battery.read_battery()
            self.assertEqual(info.percent, 31)
            self.assertEqual(info.estimate, 1350)
            self.assertIsNone(info.full_mwh)


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, page):
        end = time.monotonic() + 3
        while page._tasks and time.monotonic() < end:
            QTest.qWait(10)
        self.assertFalse(page._tasks)
        self.app.processEvents()

    def release(self, page):
        page.shutdown()
        page.hide()
        self.wait(page)
        page.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def check_grid(self, page):
        self.addCleanup(self.release, page)
        page.show()
        self.wait(page)
        for width, columns in [(1100, 2), (520, 1), (860, 2)]:
            page.resize(width, 700)
            QTest.qWait(30)
            self.assertEqual(page.horizontalScrollBar().maximum(), 0)
            self.assertEqual(page.grid._cols, columns)
            self.assertTrue(all(page.grid.rect().contains(w.geometry()) for w in page.grid.widgets()))

    def test_hardware_layout_refresh_and_fallback(self):
        data = hardware._parse({"cpus": [{"Name": "芯片" * 60}], "system": [{"Model": "X" * 300}]})
        with patch("ui.hardware_page.read_hardware", return_value=data) as query:
            page = HardwarePage()
            query.assert_not_called()
            self.check_grid(page)
            page.hide()
            page.show()
            query.assert_called_once()
            query.side_effect = RuntimeError("mock")
            page.refresh_btn.click()
            self.wait(page)
            self.assertIs(page.info, data)
            self.assertIn("上次", page.status.text())

    def test_battery_layout_and_timer(self):
        info = battery.BatteryInfo(True, status="Discharging", percent=44, full_mwh=42000,
                                   design_mwh=50000, remaining_mwh=18480, rate_mw=-15000)
        with patch("ui.battery_page.read_battery", return_value=info) as query:
            page = BatteryPage()
            query.assert_not_called()
            self.check_grid(page)
            self.assertEqual(page.health.value(), 84)
            self.assertTrue(page.timer.isActive())
            page.hide()
            self.assertFalse(page.timer.isActive())
            query.return_value = battery.BatteryInfo(False)
            page.show()
            self.wait(page)
            self.assertFalse(page.grid.isVisible())
            self.assertFalse(page.timer.isActive())
            self.assertIn("未检测到", page.status.text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
