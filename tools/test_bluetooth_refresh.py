"""离线蓝牙发现、设备合并与设备页交互回归，不启动系统查询。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
scratch = tempfile.TemporaryDirectory(prefix="nebula-devices-")
os.environ["APPDATA"] = scratch.name
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from core import windows_tools as bt
from ui.bluetooth_monitor import BluetoothMonitor, known_level
from ui.device_page import DevicePage

app = QApplication.instance() or QApplication([])
app.setQuitOnLastWindowClosed(False)


class Discovery(unittest.TestCase):
    def test_merge_cross_transport_aliases_and_zero(self):
        rows = [
            dict(name="VGN V98 Pro", address="aa:bb:cc:00:00:01", battery=0, paired=True),
            dict(name="Keyboard", address="AA-BB-CC-00-00-02", container="{ABC}", battery=20, le=True),
            dict(name="BT1", container="abc", address="aabbcc000001", le=True, model="V98 Pro"),
            dict(name="Keyboard", address="aa:bb:cc:00:00:03", battery=101),
        ]
        with patch.object(bt, "powershell", return_value=json.dumps(rows)) as query:
            result = bt.bluetooth_devices()
        self.assertEqual(len(result), 2)
        self.assertIn("BluetoothLEDevice]::GetDeviceSelectorFromConnectionStatus", query.call_args.args[0])
        a, b = result
        self.assertIsNone(a["battery"])
        self.assertEqual(b["address"], "AA:BB:CC:00:00:01")
        self.assertEqual(b["transport"], "经典 + LE")
        self.assertEqual(b["category"], "keyboard")
        self.assertEqual(known_level(b), 0)
        self.assertTrue(b["paired"])
        self.assertEqual(b["model"], "V98 Pro")
        self.assertIn("Keyboard", b["aliases"])

    def test_same_names_and_invalid_container(self):
        rows = [dict(name="Keyboard", container="00000000-0000-0000-0000-000000000000",
                     device_id=f"BluetoothLE#aa:bb:cc:00:00:02-11:22:33:44:55:0{i}") for i in (1, 2)]
        values = bt._merge_bt_rows(rows + [dict(name="Test", connected=False)])
        self.assertEqual([v["address"] for v in values], ["11:22:33:44:55:01", "11:22:33:44:55:02"])

    def test_pnp_preserves_unknown_connections(self):
        rows = [dict(name="Mouse", device_id=r"BTHLE\Dev_AABBCCDDEEFF\123", battery=5)]
        with patch.object(bt, "powershell", side_effect=[RuntimeError(), json.dumps(rows)]):
            row, = bt.bluetooth_devices()
        self.assertIsNone(row["connected"])
        self.assertIsNone(known_level(row))
        self.assertEqual(row["address"], "AA:BB:CC:DD:EE:FF")
        self.assertEqual(row["battery"], 5)

    def test_device_classes(self):
        for appearance, kind in ((961, "keyboard"), (962, "mouse"), (963, "gamepad"),
                                 (964, "gamepad"), (965, "other"), (192, "watch")):
            self.assertEqual(bt._bt_category(dict(appearance=appearance)), kind)
        self.assertEqual(bt._bt_category(dict(name="VGN V98 Pro BT1")), "keyboard")
        self.assertEqual(bt._bt_category(dict(name="VGN F1 Pro")), "mouse")

    def test_auto_refresh_coalesces_cache(self):
        monitor = BluetoothMonitor(None)
        self.addCleanup(monitor.shutdown)
        with patch.object(monitor, "refresh") as query:
            monitor._loaded([])
            monitor.refresh_if_stale()
            query.assert_not_called()
            monitor.timestamp -= 21
            monitor.refresh_if_stale()
            query.assert_called_once()


class DeviceUI(unittest.TestCase):
    def setUp(self):
        self.page = page = DevicePage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.hide)
        self.addCleanup(page.shutdown)
        self.rows = [dict(name="VGN V98 Pro", address="AA:BB:CC:DD:EE:01",
                          category="keyboard", aliases=["Alpha"], battery=0, connected=True),
                     dict(name="Mouse", address="AA:BB:CC:DD:EE:02",
                          category="mouse", battery=68, connected=True),
                     dict(name="Headset", address="AA:BB:CC:DD:EE:03",
                          category="headset", battery=None, connected=None)]
        img = QImage(80, 30, QImage.Format_RGB32)
        img.fill(Qt.darkBlue)
        path = str(Path(scratch.name) / "demo.png")
        self.assertTrue(img.save(path))
        mock = patch("ui.device_page.product_photo", side_effect=lambda r: path if r.get("name") == "VGN V98 Pro" else None)
        mock.start()
        self.addCleanup(mock.stop)
        page.monitor._loaded(self.rows)
        page.resize(970, 690)
        page.show()
        app.processEvents()

    def test_sort_search_reuse_and_details(self):
        p = self.page
        self.assertEqual(len(p.grid.widgets()), 3)
        p.order.setCurrentIndex(1)
        first = p.grid.widgets()[0]
        self.assertFalse(first.glyph._photo.isNull())
        self.assertTrue(p.grid.widgets()[1].glyph._photo.isNull())
        p.search.setText("alpha 键盘")
        self.assertEqual(p.grid.widgets(), [first])
        p.monitor._loaded(self.rows)
        self.assertIs(first, p.grid.widgets()[0])
        p.search.setText("aabbccddee02")
        self.assertEqual(p.grid.widgets()[0].row["name"], "Mouse")
        p.search.setText("其他")
        self.assertEqual(p._mode, "filtered")
        p.panel.primary.click()
        p.scope.setCurrentIndex(2)
        self.assertEqual(p.grid.widgets(), [first])
        with patch.object(p, "show_details") as details:
            QTest.keyClick(first, Qt.Key_Return)
            details.assert_called_once_with(first.row)
        with patch("ui.device_page.MessageBoxBase.exec", return_value=False):
            p.show_details(first.row)
        p.scope.setCurrentIndex(4)
        self.assertEqual(p.grid.widgets()[0].row["name"], "Headset")
        p.monitor._loaded(self.rows[:2])
        self.assertEqual(p._mode, "filtered")
        p.scope.setCurrentIndex(0)
        self.assertEqual(len(p.grid.widgets()), 2)
        self.assertFalse(p.grab().isNull())


if __name__ == "__main__":
    unittest.main(verbosity=2)
