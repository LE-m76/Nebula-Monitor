"""按需读取 Windows ETW 的 TCP / UDP 收发字节，权限不足时仅报告 TCP 连接数。

只操作自己创建的实时会话，不使用 NT Kernel Logger，不写入跟踪文件。
SystemTraceProvider 中 TcpIp / UdpIp v2 收发事件的前两个字段是 PID 和 size。
"""
from __future__ import annotations

import atexit
import ctypes as ct
import os
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field

import psutil


@dataclass(frozen=True, slots=True)
class Traffic:
    received: int = 0
    sent: int = 0
    download: float = 0.0
    upload: float = 0.0

    @property
    def total(self) -> int:
        return self.received + self.sent


@dataclass(slots=True)
class Snapshot:
    rates: dict[int, Traffic] = field(default_factory=dict)
    connections: dict[int, int] | None = None
    note: str = ""
    warming: bool = False
    unavailable: bool = False
    totals: Traffic = Traffic()


_U16, _U32, _U64 = ct.c_uint16, ct.c_uint32, ct.c_uint64
_PTR = ct.c_void_p
_GUID = ct.c_ubyte * 16
_TCP = uuid.UUID("9a280ac0-c8e0-11d1-84e2-00c04fb998a2").bytes_le
_UDP = uuid.UUID("bf3a50c5-a9c9-4988-a005-2df0b7c80f80").bytes_le
# IPv4 / IPv6 收发，排除建立连接、重传、复制等事件。
_RECV = (11, 27)
_SEND = (10, 26)


# Windows SDK: evntrace.h / evntcons.h。用不透明字段保留未读取部分的大小与对齐。
class _Properties(ct.Structure):
    _fields_ = [
        ("size", _U32), ("provider", _U32), ("historical", _U64), ("timestamp", _U64),
        ("guid", _GUID), ("clock", _U32), ("flags", _U32),  # WNODE_HEADER
        ("buffer_kb", _U32), ("min_buffers", _U32), ("max_buffers", _U32),
        ("max_file_size", _U32), ("mode", _U32), ("flush_seconds", _U32),
        ("enable_flags", _U32), ("age", _U32), ("num_buffers", _U32),
        ("free_buffers", _U32), ("events_lost", _U32), ("written", _U32),
        ("file_lost", _U32), ("realtime_lost", _U32), ("thread", _PTR),
        ("file_offset", _U32), ("name_offset", _U32), ("name", ct.c_wchar * 128),
    ]


class _Event(ct.Structure):
    _fields_ = [
        ("meta", _U64 * 3), ("provider", _GUID), ("event_id", _U16),
        ("version", ct.c_ubyte), ("channel", ct.c_ubyte), ("level", ct.c_ubyte),
        ("opcode", ct.c_ubyte), ("task", _U16), ("keyword", _U64),
        ("times", _U64), ("activity_id", _GUID), ("context", _U32),
        ("extended_count", _U16), ("length", _U16), ("extended_data", _PTR),
        ("data", ct.POINTER(_U32)), ("user_context", _PTR),
    ]


class _TraceLog(ct.Structure):
    _fields_ = [
        ("file", ct.c_wchar_p), ("logger", ct.c_wchar_p), ("time", _U64),
        ("buffers_read", _U32), ("mode", _U32),
        # EVENT_TRACE
        ("current_event", _U64 * 9), ("mof", _PTR), ("mof_length", _U32), ("client", _U32),
        # TRACE_LOGFILE_HEADER
        ("header", _U64 * 7), ("logger_name", _PTR), ("file_name", _PTR),
        ("timezone", ct.c_ubyte * 172), ("clocks", _U64 * 3),
        ("reserved", _U32), ("buffers_lost", _U32),
        # EVENT_TRACE_LOGFILEW 回调
        ("on_buffer", _PTR), ("buffer_size", _U32), ("filled", _U32), ("lost", _U32),
        ("on_event", _PTR), ("kernel", _U32), ("user_context", _PTR),
    ]


class _NetworkTrace:
    """一个控制句柄 + 一个只读消费句柄。关闭时只停止 StartTrace 成功返回的句柄。"""

    def __init__(self):
        if os.name != "nt" or ct.sizeof(_PTR) != 8:
            raise OSError("需要 64 位 Windows")
        api = self._api = ct.WinDLL("advapi32", use_last_error=True)
        api.StartTraceW.argtypes = [ct.POINTER(_U64), ct.c_wchar_p, ct.POINTER(_Properties)]
        api.OpenTraceW.argtypes = [ct.POINTER(_TraceLog)]
        api.OpenTraceW.restype = _U64
        api.ProcessTrace.argtypes = [ct.POINTER(_U64), _U32, _PTR, _PTR]
        api.ControlTraceW.argtypes = [_U64, ct.c_wchar_p, ct.POINTER(_Properties), _U32]
        api.CloseTrace.argtypes = [_U64]
        self._session = _U64()
        self._reader = None
        self._thread = None
        self._lock = threading.Lock()
        self._pending: dict[int, list[int]] = {}
        token = uuid.uuid4()
        self.name = f"NebulaMonitor.Traffic.{os.getpid()}.{token.hex[:8]}"
        p = self._props = _Properties()
        p.size = ct.sizeof(_Properties)
        p.guid = _GUID.from_buffer_copy(token.bytes_le)
        p.clock = 1  # QPC
        p.flags = 0x00020000  # WNODE_FLAG_TRACED_GUID
        # Windows 8+ 支持独立的系统事件会话，必须用自己的 GUID 和名称。
        p.mode = 0x100 | 0x02000000 | 0x10000000  # REAL_TIME | SYSTEM_LOGGER | NO_PER_PROCESSOR_BUFFERING
        p.enable_flags = 0x10000 | 0x10000000  # NETWORK_TCPIP | NO_SYSCONFIG
        p.buffer_kb, p.min_buffers, p.max_buffers, p.flush_seconds = 64, 4, 32, 1
        p.name_offset = _Properties.name.offset
        self._check(api.StartTraceW(ct.byref(self._session), self.name, ct.byref(p)))
        try:
            self._callback = ct.WINFUNCTYPE(None, ct.POINTER(_Event))(self._receive)
            log = self._log = _TraceLog()
            log.logger = self.name
            log.mode = 0x100 | 0x10000000  # REAL_TIME | EVENT_RECORD
            log.on_event = ct.cast(self._callback, _PTR)
            reader = api.OpenTraceW(ct.byref(log))
            if reader == _U64(-1).value:
                raise ct.WinError(ct.get_last_error())
            self._reader = _U64(reader)
            self._thread = threading.Thread(target=self._consume, name="NebulaTraffic", daemon=True)
            self._thread.start()
            atexit.register(self.close)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _check(code: int) -> None:
        if code:
            raise ct.WinError(code)

    def _consume(self):
        self._result = self._api.ProcessTrace(ct.byref(self._reader), 1, None, None)

    def _receive(self, pointer):
        event = pointer.contents
        code = event.opcode
        if code not in _SEND and code not in _RECV:
            return
        if event.version != 2 or event.length < 8 or not event.data or bytes(event.provider) not in (_TCP, _UDP):
            return
        pid, size = event.data[:2]
        if pid and size:
            with self._lock:
                entry = self._pending.get(pid)
                if entry is None:
                    entry = self._pending[pid] = [0, 0]
                entry[1 if code in _SEND else 0] += size

    def drain(self):
        if not self._thread.is_alive():
            self._check(self._result)
            raise OSError("网络事件会话已结束")
        stats = _Properties()
        stats.size, stats.name_offset = ct.sizeof(stats), _Properties.name.offset
        self._check(self._api.ControlTraceW(self._session, None, ct.byref(stats), 0))
        with self._lock:
            pending, self._pending = self._pending, {}
        return pending, bool(stats.events_lost or stats.realtime_lost)

    def close(self):
        if self._reader is not None:
            self._api.CloseTrace(self._reader)
        if self._session.value:
            # 只按本实例句柄停止，绝不按会话名称接管或结束其它跟踪。
            result = self._api.ControlTraceW(self._session, None, ct.byref(self._props), 1)
            if result not in (0, 6, 4201):  # 会话可能已被系统停止或回收。
                self._check(result)
            self._session = _U64()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self._reader = None
        atexit.unregister(self.close)


def _fallback_reason(exc: Exception) -> str:
    if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 1314):
        return "权限不足，进程网速需要管理员权限"
    code = getattr(exc, "winerror", None)
    return f"网络事件不可用（Windows {code}）" if code else "当前系统无法读取网络事件"


class TrafficSession:
    """一个页面可见期内的会话。sample / close 均由后台工作线程调用。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._trace = None
        self._closed = False
        self._fallback = ""
        self._last = None
        self._stats = {}
        self._identities = {}
        self._totals = Traffic()

    def close(self):
        with self._lock:
            self._closed = True
            if self._trace is not None:
                self._trace.close()
                self._trace = None
            self._stats.clear()
            self._identities.clear()

    def sample(self, rows) -> Snapshot:
        with self._lock:
            if self._closed:
                return Snapshot()
            if not self._fallback:
                try:
                    if self._trace is None:
                        self._trace = _NetworkTrace()
                        self._last = time.monotonic()
                        self._identities = {r.pid: (r.pid, r.started, r.name) for r in rows if r.pid}
                        return Snapshot(warming=True)
                    return self._read(rows)
                except (OSError, AttributeError) as exc:
                    if self._trace is not None:
                        self._trace.close()
                        self._trace = None
                    self._fallback = _fallback_reason(exc)
            try:
                connections = Counter(c.pid for c in psutil.net_connections("tcp")
                                      if c.pid and c.status == psutil.CONN_ESTABLISHED)
            except (OSError, psutil.Error):
                return Snapshot(connections={}, note=f"{self._fallback}，也无法读取 TCP 连接",
                                unavailable=True)
            return Snapshot(connections=dict(connections), note=f"{self._fallback}，仅显示已建立的 TCP 连接数")

    def _read(self, rows):
        pending, dropped = self._trace.drain()
        now = time.monotonic()
        elapsed = max(0.001, now - self._last)
        self._last = now
        # 会话总量保留已退出进程的数据，排行榜只展示仍可操作的进程。
        received = sum(s[0] for s in pending.values())
        sent = sum(s[1] for s in pending.values())
        self._totals = Traffic(self._totals.received + received, self._totals.sent + sent,
                               received / elapsed, sent / elapsed)
        current, rates, identities = {}, {}, {}
        for row in rows:
            if not row.pid:
                continue
            key = identities[row.pid] = (row.pid, row.started, row.name)
            if self._identities.get(row.pid, key) != key:
                # 相邻采样间 PID 被复用，该区间无法安全区分新旧进程。
                continue
            received, sent = pending.get(row.pid, (0, 0))
            prev_received, prev_sent = self._stats.get(key, (0, 0))
            total = (prev_received + received, prev_sent + sent)
            if total[0] or total[1]:
                current[key] = total
                rates[row.pid] = Traffic(*total, received / elapsed, sent / elapsed)
        self._stats = current
        self._identities = identities
        note = "检测到事件丢失，流量可能偏低" if dropped else ""
        return Snapshot(rates=rates, note=note, totals=self._totals)
