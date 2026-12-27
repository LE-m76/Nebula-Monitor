"""只使用独立临时目录和模拟回收站，覆盖空间分析及磁盘清理。"""
import os
import tempfile
import time
import unittest
import sys
from concurrent.futures import CancelledError
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import disk_cleaner as cleaner, space_scan, file_tools


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="nebula-safe-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def add_file(self, path, size, days=0):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"a" * size)
        stamp = time.time() - days * 86400 - 1
        os.utime(p, (stamp, stamp))
        return p

    def measure(self, **opts):
        paths = opts.pop("paths", [str(self.root)])
        item = cleaner.CleanTarget("test", "测试缓存", "cache", paths, "", **opts)
        with patch.object(cleaner, "build_targets", return_value=[item]):
            return cleaner.scan()[0]

    def test_deep_scan_refresh_and_top(self):
        old = self.add_file("a/b/c/d/test.bin", 32)
        self.add_file("other/file.bin", 7)
        self.add_file("readme.txt", 3)
        r = space_scan.scan(self.root, max_depth=1, top_n=2)
        self.assertEqual((r.bytes, r.files, r.dirs), (42, 3, 5))
        node = r.root.sorted_children()[0]
        self.assertFalse(node.complete)
        self.assertEqual(node.find_top()[0][1], str(old))
        old.unlink()
        self.add_file("a/b/new.txt", 4)
        space_scan.graft(node, space_scan.scan(node.path), r)
        self.assertTrue(node.complete)
        self.assertEqual((r.bytes, r.root.size, r.files, r.root.dirs), (14, 14, 3, 5))
        self.assertEqual([p[0] for p in r.top], [7, 4])
        self.assertEqual([p[0] for p in node.find_top()], [4])
        self.assertEqual(space_scan.scan(self.root, top_n=0).top, [])
        self.assertEqual(space_scan.scan(self.root, max_nodes=1).root.size, 14)
        self.assertEqual(file_tools.scan_space(self.root)["count"], 3)
        r.release()
        self.assertIsNone(node.parent)

    def test_cancel_inside_one_folder(self):
        for i in range(40):
            self.add_file(str(i), 5)
        state = space_scan.ScanState()
        with patch.object(state.cancel, "is_set", side_effect=lambda: state.files >= 5):
            r = space_scan.scan(self.root, state)
        self.assertTrue(r.cancelled)
        self.assertEqual((r.files, r.bytes), (5, 25))
        stop = Event()
        stop.set()
        with self.assertRaises(CancelledError):
            cleaner.scan(cancel=stop)
        with self.assertRaises(InterruptedError):
            file_tools.directory_tree(self.root, cancel=stop)

    def test_nested_patterns_and_protection(self):
        a = self.add_file("目录/😀.db", 5, 8)
        fresh = self.add_file("new.db", 10)
        other = self.add_file("目录/important.txt", 30, 8)
        bundle = self.add_file("_MEI101/old.db", 100, 8)
        item = self.measure(paths=[str(self.root), str(a.parent), str(self.root)],
                            globs=("*.db",), min_days=7)
        self.assertEqual((item.size_bytes, item.file_count, item.protected), (5, 1, 2))
        self.assertEqual(item.preview, [(5, str(a))])
        out = cleaner.clean_target(item)
        self.assertEqual((out["removed_files"], out["freed_bytes"]), (1, 5))
        self.assertFalse(a.exists())
        self.assertTrue(all(p.exists() for p in (fresh, other, bundle)))

    def test_temp_keeps_recovery_documents_and_partial_downloads(self):
        for file in ("report.docx", "autosave/temp.bin", "movie.part", "cache.bak", "test.tmp"):
            self.add_file(file, 30, 15)
        target = cleaner._measure(cleaner.CleanTarget("user_temp", "临时", "测试",
                                                      [str(self.root)], "", min_days=7))
        self.assertEqual(target.file_count, 1)
        self.assertEqual(target.preview[0][1], str(self.root/"test.tmp"))

    def test_changed_added_moved_linked_or_locked_files_survive(self):
        changed = self.add_file("changed.db", 10)
        moved = self.add_file("moved.db", 15)
        linked = self.add_file("shared.db", 30)
        locked = self.add_file("locked.db", 3)
        item = self.measure()
        new = self.add_file("new.db", 33)
        changed.write_bytes(b"changed")
        moved = moved.rename(self.root / "renamed")
        os.link(linked, self.root / "link")
        with locked.open("rb"):
            out = cleaner.clean_target(item)
        self.assertTrue(all(p.exists() for p in (new, changed, moved, linked)))
        if os.name == "nt":
            self.assertTrue(locked.exists())
            self.assertEqual(out["skipped_files"], 4)
        self.assertEqual(cleaner.clean_target(item)["removed_files"], 0)

    def test_no_scan_no_delete_and_manage_only(self):
        original = self.add_file("preserved", 12)
        item = cleaner.CleanTarget("test", "测试", "cache", [str(self.root)], "")
        self.assertTrue(cleaner.clean_target(item)["errors"])
        self.assertTrue(cleaner.clean_target(self.measure(removable=False))["errors"])
        self.assertTrue(original.exists())
        with patch.object(cleaner, "_empty_recycle_bin") as empty, \
                patch.object(cleaner, "_recycle_bin_size", side_effect=[(5, 1), (7, 2)]):
            recycle = cleaner._measure(cleaner.CleanTarget("recycle_bin", "回收站", "", [], ""))
            self.assertTrue(cleaner.clean_target(recycle)["errors"])
            empty.assert_not_called()

    def test_multiple_blocks_cancel_keeps_remaining(self):
        for i in range(520):
            self.add_file(f"{i:04d}.db", 1)
        item = self.measure()
        self.assertEqual(len(item._blocks), 2)
        stop = Event()
        out = cleaner.clean_target(item, cancel=stop, progress=lambda _: stop.set())
        self.assertEqual(out["removed_files"], 512)
        self.assertEqual(len(list(self.root.iterdir())), 8)

    def test_symlink_and_reparse_points(self):
        real = self.add_file("real/test.txt", 3)
        redirect = self.root / "shortcut"
        try:
            redirect.symlink_to(real.parent, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            import _winapi
            _winapi.CreateJunction(str(real.parent), str(redirect))
        try:
            r = space_scan.scan(self.root)
            self.assertEqual((r.files, r.bytes, r.links), (1, 3, 1))
            self.assertEqual(self.measure(paths=[str(redirect)]).file_count, 0)
            with self.assertRaises(OSError):
                space_scan.scan(redirect)
        finally:
            if redirect.is_symlink():
                redirect.unlink()
            else:
                redirect.rmdir()
        self.assertTrue(real.is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
