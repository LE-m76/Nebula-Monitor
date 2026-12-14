"""只使用模拟的计数器和设备，不访问历史库或修改系统设置。"""
import os
import sys
import unittest
from pathlib import Path
from queue import Queue
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import gpu_stats, network, sys_stats
from workers.poller import StatsPoller


def _net(n):
    return NS(bytes_sent=n, bytes_recv=n * 2)


class Sampling(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows drive mask")
    def test_partition_cache_keeps_usage_live_and_follows_drive_changes(self):
        disks = [NS(device="C:", mountpoint="C:", fstype="NTFS")]
        with patch.object(sys_stats, "_partition_cache", None), \
             patch.object(sys_stats._ct.windll.kernel32, "GetLogicalDrives",
                          side_effect=[4, 4, 12, 12]), \
             patch("time.monotonic", side_effect=[1, 2, 3, 34]), \
             patch("psutil.disk_partitions", return_value=disks) as enumerate_disks, \
             patch("psutil.disk_usage", side_effect=[
                 NS(total=100, used=n, free=100-n, percent=n) for n in range(4)]) as usage:
            self.assertEqual([sys_stats.collect_disks()[0].percent for _ in range(4)],
                             [0, 1, 2, 3])
            self.assertEqual(enumerate_disks.call_count, 3)
            self.assertEqual(usage.call_count, 4)

    def test_network_frame_shared_across_independent_baselines(self):
        sampler = network.NetworkSampler()
        readings = [{"A": _net(100)}, {"A": _net(125)}, {"A": _net(175), "B": _net(10000)},
                    {"A": _net(195)}]
        with patch.object(network, "_SHARED", sampler), patch.object(sys_stats, "_io_last", {}), \
             patch("time.monotonic") as clock, patch("psutil.disk_io_counters", return_value=None), \
             patch("psutil.net_io_counters", side_effect=readings) as counters, \
             patch("psutil.net_if_addrs", return_value={}), patch("psutil.net_if_stats", return_value={}):
            clock.return_value = 1
            self.assertEqual(sys_stats.collect_io().net_down_bps, 0)
            self.assertEqual(sampler.sample()[0]["down"], 0)
            clock.return_value = 2
            self.assertEqual(sys_stats.collect_io().net_down_bps, 50)
            clock.return_value = 3
            self.assertEqual(sys_stats.collect_io().net_down_bps, 100)
            # 详情页跳过一帧，新增网卡的累计值不应计入瞬时速率。
            self.assertEqual(sampler.sample()[0]["down"], 75)
            clock.return_value = 4
            self.assertEqual(sys_stats.collect_io().net_down_bps, 40)
            self.assertEqual(sampler.sample()[0]["received"], 190)
            self.assertEqual(counters.call_count, 4)

    def test_network_metadata_expires_and_retries_on_failure(self):
        sampler = network.NetworkSampler()
        with patch("time.monotonic", side_effect=[1, 2, 3, 6, 7]), \
             patch("psutil.net_io_counters", side_effect=[{"A": _net(n)} for n in range(4)]
                   + [{"B": _net(1)}]), \
             patch("psutil.net_if_addrs", side_effect=[OSError(), {}, {}, {}]) as addresses, \
             patch("psutil.net_if_stats", return_value={}):
            for count in [1, 2, 2, 3, 4]:
                sampler.sample()
                self.assertEqual(addresses.call_count, count)

    def test_ten_second_refresh_still_reports_rates(self):
        sampler = network.NetworkSampler()
        config = NS(get_settings=lambda: NS(refresh_ms=10000))
        with patch.dict(sys.modules, {"core.config": config}), \
             patch("time.monotonic", side_effect=[1, 11.2, 40]), \
             patch("psutil.net_io_counters", side_effect=[{"A": _net(n)} for n in (0, 102, 200)]), \
             patch("psutil.net_if_addrs", return_value={}), patch("psutil.net_if_stats", return_value={}):
            self.assertEqual(sampler.sample()[0]["up"], 0)
            self.assertAlmostEqual(sampler.sample()[0]["up"], 10)
            self.assertEqual(sampler.sample()[0]["up"], 0)

    def test_nvml_driver_lookup_and_shutdown(self):
        lib = Mock()
        lib.nvmlDeviceGetCount.return_value = 1
        lib.nvmlSystemGetDriverVersion.return_value = b"123"
        lib.nvmlDeviceGetUtilizationRates.return_value = NS(gpu=23)
        lib.nvmlDeviceGetMemoryInfo.return_value = NS(total=100, used=15)
        with patch.dict(sys.modules, {"pynvml": lib}), patch.object(gpu_stats, "_state", {"ready": False}):
            for _ in range(3):
                self.assertEqual(gpu_stats.collect_gpu().driver_version, "123")
            lib.nvmlSystemGetDriverVersion.assert_called_once()
            self.assertEqual(lib.nvmlDeviceGetUtilizationRates.call_count, 3)
            gpu_stats.shutdown()
            gpu_stats.shutdown()
            lib.nvmlShutdown.assert_called_once()
            lib.nvmlDeviceGetCount.return_value = 0
            self.assertFalse(gpu_stats.collect_gpu().available)
            self.assertEqual(lib.nvmlShutdown.call_count, 2)

    def test_polling_cadence_and_partial_failure(self):
        poller = StatsPoller()
        with patch("workers.poller.sys_stats") as stats, patch("workers.poller.gpu_stats") as gpu:
            stats.collect_disks.side_effect = [OSError(), ["disk"], OSError()]
            for tick in range(7):
                poller._last = poller._collect(tick, False)
                self.assertIn("cpu", poller._last)
                self.assertEqual(poller._last["disks"], [] if tick < 3 else ["disk"])
            self.assertEqual(stats.collect_cpu.call_count, 7)
            self.assertEqual(gpu.collect_gpu.call_count, 4)
            self.assertEqual(stats.collect_system_info.call_count, 1)

    def test_wait_is_interruptible_including_pause_and_background(self):
        poller = StatsPoller(interval_ms=10000)
        waits = Queue()
        wait = poller._wake.wait

        def observe(timeout=None):
            waits.put(timeout)
            return wait(timeout)

        records = Mock()
        with patch.dict(sys.modules, {"core.records": records}), \
             patch.object(poller._wake, "wait", side_effect=observe), \
             patch.object(poller, "_collect", return_value={}) as collect, \
             patch.object(sys_stats, "prime_counters") as prime, patch.object(gpu_stats, "shutdown") as close:
            poller.start()
            try:
                self.assertGreater(waits.get(timeout=2), 8)
                poller.set_paused(True)
                self.assertIsNone(waits.get(timeout=2))
                self.assertEqual(collect.call_count, 1)
                poller.set_paused(False)
                self.assertGreater(waits.get(timeout=2), 8)
                poller.set_background(True)
                self.assertGreater(waits.get(timeout=2), 28)
                poller.set_interval(500)
                self.assertLessEqual(waits.get(timeout=2), 5)
                poller.set_background(False)
                self.assertLessEqual(waits.get(timeout=2), .5)
                collect.assert_called_with(0, False)
                self.assertEqual(prime.call_count, 2)
                records.record_sample.assert_called_once()
                poller.set_paused(True)
                self.assertIsNone(waits.get(timeout=2))
            finally:
                poller.stop()
                self.assertTrue(poller.wait(2000))
            close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
