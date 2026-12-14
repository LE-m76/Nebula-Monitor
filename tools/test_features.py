"""Regression checks for real file operations, history and sampler baselines. Uses isolated temp data."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
scratch = tempfile.TemporaryDirectory(prefix='nebula-tests-')
os.environ['APPDATA'] = scratch.name
from core import file_tools, records
from core.network import NetworkSampler
from core.image_processing import process_images


class Features(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=scratch.name)
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_hash(self):
        p = self.root/'test.txt'
        p.write_bytes(b'abc')
        self.assertEqual(file_tools.hash_file(p),'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

    def test_scan_whitelist_size_and_cancel(self):
        from concurrent.futures import CancelledError
        from threading import Event
        from core import disk_cleaner

        (self.root / "nested").mkdir()
        (self.root / "nested" / "example.db").write_bytes(b"abc")
        (self.root / "other.bin").write_bytes(b"12345")
        (self.root / "test.db").write_bytes(b"xy")
        self.assertEqual(disk_cleaner._dir_size(str(self.root)), (10, 3))
        target = disk_cleaner.CleanTarget("test", "test", "cache", [str(self.root)], "", globs=("*.db",))
        with patch.object(disk_cleaner, "build_targets", return_value=[target]):
            result = disk_cleaner.scan()[0]
            self.assertEqual((result.size_bytes, result.file_count), (5, 2))
            cancel = Event()
            cancel.set()
            with self.assertRaises(CancelledError):
                disk_cleaner.scan(cancel=cancel)

    def test_update_cache_is_per_installed_version(self):
        from core import updates
        with patch.object(updates, "_cache_file", return_value=self.root / "cached.json"):
            updates._write_cache(dict(tag="v2.4.1", new=True))
            self.assertTrue(updates._read_cache()["new"])
            with patch.object(updates, "VERSION", "2.4.1"):
                self.assertIsNone(updates._read_cache())

    def test_rename_rejects_collision(self):
        a,b = self.root/'a.txt',self.root/'b.txt'
        a.write_text('a'); b.write_text('b')
        with self.assertRaises(FileExistsError):
            file_tools.rename_plan([a],'a','b')
        self.assertEqual(a.read_text(),'a')
        self.assertEqual(b.read_text(),'b')

    def test_rename_swap(self):
        a,b = self.root/'a.txt',self.root/'b.txt'
        a.write_text('a'); b.write_text('b')
        file_tools.apply_rename([(str(a),str(b)),(str(b),str(a))])
        self.assertEqual(a.read_text(),'b')
        self.assertEqual(b.read_text(),'a')

    def test_rename_rolls_back(self):
        a,b = self.root/'a.txt',self.root/'b.txt'
        a.write_text('a')
        real = os.rename
        def fail(source,target):
            if target==str(b):
                raise PermissionError('test failure')
            return real(source,target)
        with patch('core.file_tools.os.rename',side_effect=fail):
            with self.assertRaises(PermissionError):
                file_tools.apply_rename([(str(a),str(b))])
        self.assertEqual(a.read_text(),'a')
        self.assertFalse(b.exists())

    def test_directory_and_space(self):
        (self.root/'sub').mkdir()
        (self.root/'sub'/'a.bin').write_bytes(b'abc')
        data = file_tools.scan_space(self.root)
        self.assertEqual(data['folders'],[('sub',3)])
        self.assertIn('a.bin',file_tools.directory_listing(self.root))

    def test_network_baseline_and_reset(self):
        sampler = NetworkSampler()
        with patch('core.network.psutil.net_if_addrs',return_value={}),patch('core.network.psutil.net_if_stats',return_value={}):
            with patch('core.network.psutil.net_io_counters',return_value={'A':NS(bytes_sent=100,bytes_recv=200)}),patch('core.network.time.monotonic',return_value=1):
                first = sampler.sample()[0]
            with patch('core.network.psutil.net_io_counters',return_value={'A':NS(bytes_sent=300,bytes_recv=600)}),patch('core.network.time.monotonic',return_value=3):
                second = sampler.sample()[0]
            with patch('core.network.psutil.net_io_counters',return_value={'A':NS(bytes_sent=0,bytes_recv=0)}),patch('core.network.time.monotonic',return_value=4):
                reset = sampler.sample()[0]
        self.assertEqual(first['up'],0)
        self.assertEqual(second['down'],200)
        self.assertEqual(reset['down'],0)

    def test_history_and_export(self):
        records.record_sample({'cpu':NS(percent=12),'mem':NS(percent=34)})
        rows = records.samples()
        self.assertTrue(rows)
        self.assertEqual(rows[-1][1:3],(12,34))
        records.record_clean('测试',{'freed_bytes':123,'errors':['无法读取']})
        self.assertEqual(records.cleanings()[0][2],123)
        records.export_csv(self.root/'history.csv',['时间'],[[123]])
        self.assertIn('时间',(self.root/'history.csv').read_text(encoding='utf-8-sig'))

    def test_image_crop_rotation_metadata(self):
        from PIL import Image
        src = self.root/'source.jpg'
        im = Image.new('RGB',(100,60),'red')
        exif = im.getexif(); exif[270]='private metadata'
        im.save(src,exif=exif)
        results = process_images([str(src)],str(self.root),rotation=90,crop=(0,0,80,40))
        self.assertTrue(results[0].startswith('完成'))
        with Image.open(self.root/'source_processed.png') as output:
            self.assertEqual(output.size,(40,80))
            self.assertFalse(output.getexif())
        self.assertTrue(src.exists())

    def test_windows_file_owner_detection(self):
        import subprocess
        from core.windows_tools import file_owners
        path = self.root/'held.txt'
        path.write_text('locked test file')
        script = 'import sys; f=open(sys.argv[1],"rb"); print("ready",flush=True); input(); f.close()'
        child = subprocess.Popen([sys.executable,'-c',script,str(path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'ready')
            owners = file_owners(str(path))
            import psutil
            # Windows venv python.exe may be a redirector with a real interpreter child.
            expected = {str(child.pid),*[str(p.pid) for p in psutil.Process(child.pid).children(recursive=True)]}
            self.assertTrue(expected.intersection(row[0] for row in owners),(expected,owners))
        finally:
            child.communicate('\n',timeout=5)

    def test_update_stages_only_verified_release_asset(self):
        import hashlib
        from io import BytesIO
        import shutil
        from zipfile import ZipFile
        from core import updates

        package = BytesIO()
        with ZipFile(package, "w") as archive:
            archive.writestr("Nebula-Monitor-2.4.0.exe", b"MZ test")
            archive.writestr("../outside.txt", b"ignored")
        content = package.getvalue()
        metadata = {
            "name": "Nebula-Monitor-2.4.0-windows-x64.zip",
            "state": "uploaded",
            "digest": "sha256:" + hashlib.sha256(content).hexdigest(),
            "browser_download_url": updates.RELEASE_ROOT + "download/v2.4.0/Nebula-Monitor-2.4.0-windows-x64.zip",
            "size": len(content),
        }

        class Response(BytesIO):
            def geturl(self):
                return "https://release-assets.githubusercontent.com/example"

        asset = updates.choose_asset("v2.4.0", [metadata])
        with patch("core.updates.tempfile.mkdtemp", wraps=tempfile.mkdtemp) as temp:
            def open_fixture(_, **kwargs):
                return Response(content)
            target = updates.stage_update(asset, opener=open_fixture)
            try:
                self.assertEqual(b"MZ test", target.read_bytes())
                self.assertEqual([target], list(target.parent.iterdir()))
            finally:
                shutil.rmtree(target.parent)
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                updates.stage_update({**asset, "sha256": "0"*64}, opener=open_fixture)
            self.assertEqual(temp.call_count, 2)

    def test_bluetooth_falls_back_without_claiming_a_connection(self):
        from core.windows_tools import bluetooth_devices
        rows = [{"name": "演示鼠标", "address": "02:00:00:00:00:12", "transport": "蓝牙 LE",
                 "class": "Mouse", "battery": 0}]
        with patch("core.windows_tools.powershell", side_effect=RuntimeError("WinRT timed out")), \
             patch("core.windows_tools._bluetooth_pnp_devices", return_value=rows):
            result = bluetooth_devices()
        self.assertIsNone(result[0]["connected"])
        self.assertEqual(result[0]["category"], "mouse")
        self.assertEqual(result[0]["battery"], 0)

    def test_update_policy_restores_previous_value(self):
        import uuid
        import winreg
        from core import update_policy

        key_name = r"Software\NebulaMonitorTests" + chr(92) + uuid.uuid4().hex
        real_open = winreg.OpenKey
        real_create = winreg.CreateKeyEx
        flags = winreg.KEY_READ | winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY
        try:
            with patch("core.update_policy.winreg.OpenKey",
                       side_effect=lambda hive, path, reserved, access: real_open(winreg.HKEY_CURRENT_USER, key_name, reserved, access)), \
                 patch("core.update_policy.winreg.CreateKeyEx",
                       side_effect=lambda hive, path, reserved, access: real_create(winreg.HKEY_CURRENT_USER, key_name, reserved, access)):
                self.assertEqual(update_policy.update_policy_state(), (False, False))
                self.assertEqual(update_policy.set_automatic_updates_blocked(True), (True, True))
                self.assertEqual(update_policy.set_automatic_updates_blocked(False), (False, False))
                with real_open(winreg.HKEY_CURRENT_USER, key_name, 0, flags) as key:
                    with self.assertRaises(FileNotFoundError):
                        winreg.QueryValueEx(key, update_policy.POLICY_VALUE)
                    winreg.SetValueEx(key, update_policy.POLICY_VALUE, 0, winreg.REG_DWORD, 0)
                update_policy.set_automatic_updates_blocked(True)
                update_policy.set_automatic_updates_blocked(False)
                with real_open(winreg.HKEY_CURRENT_USER, key_name, 0, flags) as key:
                    self.assertEqual(winreg.QueryValueEx(key, update_policy.POLICY_VALUE), (0, winreg.REG_DWORD))
                    winreg.SetValueEx(key, update_policy.POLICY_VALUE, 0, winreg.REG_DWORD, 1)
                self.assertEqual(update_policy.update_policy_state(), (True, False))
                with self.assertRaises(RuntimeError):
                    update_policy.set_automatic_updates_blocked(False)
        finally:
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_name, winreg.KEY_WOW64_64KEY)

    def test_startup_toggle_round_trip_isolated_key(self):
        import winreg
        import uuid
        from core.windows_tools import toggle_startup
        key = r'Software\NebulaMonitorTests'+chr(92)+uuid.uuid4().hex
        command = r'C:\Example\test.exe'
        access = winreg.KEY_READ|winreg.KEY_WRITE|winreg.KEY_WOW64_64KEY
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,key,0,access) as handle:
            winreg.SetValueEx(handle,'Test',0,winreg.REG_SZ,command)
        row = dict(path=key,hive=winreg.HKEY_CURRENT_USER,view=winreg.KEY_WOW64_64KEY,name='Test',command=command,disabled=False)
        try:
            toggle_startup(row)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key+r'\NebulaDisabled',0,access) as handle:
                self.assertEqual(winreg.QueryValueEx(handle,'Test')[0],command)
            row.update(path=key+r'\NebulaDisabled',disabled=True)
            toggle_startup(row)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key,0,access) as handle:
                self.assertEqual(winreg.QueryValueEx(handle,'Test')[0],command)
        finally:
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER,key+r'\NebulaDisabled',winreg.KEY_WOW64_64KEY)
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER,key,winreg.KEY_WOW64_64KEY)


if __name__=='__main__':
    unittest.main(verbosity=2)
