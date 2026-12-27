"""在临时配置中验证离线设备图库和 Qt 解码，不访问用户蓝牙或剪贴板。"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from hashlib import sha256
from io import BytesIO
from threading import Event
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import device_photos as photos
from core.device_catalog import CATALOG


class DevicePhotos(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        local = patch.dict(os.environ, {"LOCALAPPDATA": temp.name})
        local.start()
        self.folder = self.temp / "NebulaMonitor" / "device_photos"
        self.folder.mkdir(parents=True)
        for model in CATALOG:
            (self.folder / (model + ".png")).touch()
        self.addCleanup(local.stop)

    def test_names_and_revisions(self):
        for name, slug in (
            ("VGN V98 PRO", "vgn-v98-pro"),
            ("VGN V98Pro V2 BT1", "vgn-v98-pro-v2"),
            ("ＶＧＮ Ｖ９８ＰＲＯ Ｖ３ ＢＴ２", "vgn-v98-pro-v3"),
            ("VGN-V98Pro_V4 8K", "vgn-v98-pro-v4"),
            ("VGN V87 V2 BT3", "vgn-v87-v2"),
            ("VGN N75 Pro Keyboard", "vgn-n75-pro"),
            ("VGN N75 V2 (BT1)", "vgn-n75-v2"),
            ("VGN 海妖 V2", "vgn-haiyao-v2"),
            ("罗技 M650", "logi-m650"),
            ("Logitech MX Anywhere 3S", "logi-anywhere-3s"),
            ("MX Master 3S", "logi-master-3s"),
            ("Logi Zone Vibe 100", "logi-zone-vibe-100"),
        ):
            with self.subTest(name=name):
                self.assertEqual(photos._model(name), slug)
                self.assertIn(slug, CATALOG)

    def test_unknown_or_mixed_model_is_not_guessed(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")):
            for name in ("", None, "Bluetooth Keyboard", "VGN", "VGN V98",
                         "V98 Pro V3", "VGN V98 Pro V5", "VGN V87 V2 Max",
                         "VGN V87 + VGN S99", "M650", "other MX Master 3S",
                         "Logitech MX Master 3", "VGN ../v98pro", "VGN V87\0"):
                with self.subTest(name=name):
                    self.assertIsNone(photos.device_photo(name))

    def test_local_override_and_missing_resource(self):
        personal = self.folder / "vgn-v87.png"
        self.assertEqual(photos.device_photo("VGN V87 BT1"), str(personal))
        personal.unlink()
        self.assertIsNone(photos.device_photo("VGN V87"))

    def test_every_model_has_a_pinned_source(self):
        names = (["VGN " + k for k in photos._VGN]
                 + ["Logitech " + k for k in photos._LOGI_SHORT]
                 + list(photos._LOGI_NAMES))
        self.assertEqual({photos._model(n) for n in names}, set(CATALOG))
        self.assertEqual(len(CATALOG), 34)
        for url, digest in CATALOG.values():
            self.assertEqual(urlsplit(url).scheme, "https")
            self.assertIn(urlsplit(url).hostname, {"resource.logitech.com", "static.vgnclub.com"})
            self.assertRegex(digest, r"^[a-f0-9]{64}$")

    def test_sync_preserves_existing_and_validates_downloads(self):
        file = self.folder / "vgn-v87.png"
        file.unlink()
        data = b"\x89PNG\r\n\x1a\nfixture"
        with patch("urllib.request.urlopen", return_value=BytesIO(data)) as get:
            self.assertEqual(photos.download_gallery(Event(), lambda _: None), (33, 34))
            get.assert_called_once()
        self.assertFalse(file.exists())
        with patch.dict(CATALOG, {"vgn-v87": ("https://static.vgnclub.com/v87.png", sha256(data).hexdigest())}), \
             patch("urllib.request.urlopen", return_value=BytesIO(data)) as get:
            self.assertEqual(photos.download_gallery(Event(), lambda _: None), (34, 34))
            get.assert_called_once()
        self.assertEqual(file.read_bytes(), data)

    def test_stopped_download_never_requests(self):
        (self.folder / "vgn-v87.png").unlink()
        stop = Event()
        stop.set()
        with patch("urllib.request.urlopen") as get:
            photos.download_gallery(stop, lambda _: None)
            get.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
