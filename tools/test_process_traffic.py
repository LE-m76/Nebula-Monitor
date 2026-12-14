"""进程流量计量测试。加 --live 在本机测试临时实时会话和回环收发。"""
import ctypes as ct
import os
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import process_traffic as pt
from core.processes import ProcessRow


def sample_process(pid=120, started=1.0):
    return ProcessRow(pid, "test.exe", 0, 0, "", started=started)


class TrafficTests(unittest.TestCase):
    def test_only_tcp_udp_transfer_records_are_counted(self):
        trace = object.__new__(pt._NetworkTrace)
        trace._lock = threading.Lock()
        trace._pending = {}
        data = (pt._U32 * 2)(27, 500)

        def emit(guid, op, length=8):
            event = pt._Event(provider=pt._GUID.from_buffer_copy(guid), version=2, opcode=op,
                              length=length, data=data)
            trace._receive(ct.pointer(event))

        emit(pt._TCP, 10)
        emit(pt._TCP, 26)
        emit(pt._UDP, 11)
        emit(pt._UDP, 27)
        emit(pt._UDP, 11, length=4)
        emit(pt._TCP, 14)  # 重传
        emit(pt._TCP, 18)  # 复制
        emit(bytes(16), 10)
        self.assertEqual(trace._pending, {27: [1000, 1000]})

    @patch("core.process_traffic._NetworkTrace")
    @patch("core.process_traffic.time.monotonic", side_effect=[0, 2, 3, 4, 5])
    def test_counters_rate_pid_reuse_and_close(self, _, factory):
        session = pt.TrafficSession()
        factory.assert_not_called()
        rows = [sample_process()]
        self.assertTrue(session.sample(rows).warming)
        native = factory.return_value
        native.drain.side_effect = [({120: [1000, 300]}, False), ({}, False),
                                    ({120: [10, 5]}, True), ({120: [50, 20]}, False)]
        first = session.sample(rows)
        self.assertEqual(first.rates[120], pt.Traffic(1000, 300, 500, 150))
        self.assertEqual(session.sample(rows).rates[120], pt.Traffic(1000, 300, 0, 0))
        new_rows = [sample_process(started=2.0)]
        reused = session.sample(new_rows)
        self.assertNotIn(120, reused.rates)
        self.assertIn("丢失", reused.note)
        last = session.sample(new_rows)
        self.assertEqual(last.rates[120].total, 70)
        self.assertEqual(last.totals.total, 1385)
        session.close()
        session.close()
        session.sample(rows)
        native.close.assert_called_once()
        factory.assert_called_once()

    @patch("core.process_traffic._NetworkTrace", side_effect=PermissionError())
    @patch("core.process_traffic.psutil.net_connections")
    def test_permission_fallback_is_not_an_io_estimate(self, connections, factory):
        connections.return_value = [SimpleNamespace(pid=120, status=status)
                                    for status in ("ESTABLISHED", "LISTEN", "ESTABLISHED")]
        session = pt.TrafficSession()
        snap = session.sample([sample_process()])
        self.assertIn("权限不足", snap.note)
        self.assertEqual(snap.connections, {120: 2})
        self.assertFalse(snap.rates)
        connections.side_effect = PermissionError()
        self.assertTrue(session.sample([]).unavailable)
        factory.assert_called_once()
        session.close()


def verify_loopback():
    """只与本机回环通信，不写入数据文件。"""
    session = pt.TrafficSession()
    rows = [sample_process(os.getpid())]
    try:
        first = session.sample(rows)
        if first.connections is not None:
            raise RuntimeError(first.note)
        with socket.socket() as listener, socket.socket() as client:
            listener.settimeout(2)
            client.settimeout(2)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            client.connect(listener.getsockname())
            receiver, _ = listener.accept()
            with receiver:
                receiver.settimeout(2)
                client.sendall(bytes(10240))
                remaining = 10240
                while remaining:
                    chunk = receiver.recv(remaining)
                    if not chunk:
                        raise AssertionError("TCP loopback closed early")
                    remaining -= len(chunk)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.settimeout(2)
            udp.bind(("127.0.0.1", 0))
            udp.sendto(bytes(8192), udp.getsockname())
            assert len(udp.recv(8192)) == 8192
        for _ in range(8):
            time.sleep(0.5)
            counted = session.sample(rows).rates.get(os.getpid(), pt.Traffic())
            if counted.sent >= 18432 and counted.received >= 18432:
                print("ETW loopback bytes", counted.sent, counted.received)
                return
        raise AssertionError(counted)
    finally:
        session.close()


if __name__ == "__main__":
    if "--live" in sys.argv:
        sys.argv.remove("--live")
        verify_loopback()
    unittest.main()
