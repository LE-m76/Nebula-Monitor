"""Per-adapter throughput and connection snapshots, kept separate from overview baselines."""
import socket
import time

import psutil

# 网卡类型的排序：物理网卡在前，虚拟 / 回环在后
KIND_ORDER = {"以太网": 0, "WLAN": 1, "蜂窝": 2, "蓝牙": 3, "其他": 4, "虚拟": 5, "回环": 6}
_VIRTUAL_HINTS = (
    "vethernet", "virtual", "vmware", "virtualbox", "hyper-v", "vpn", "wintun", "wsl",
    "docker", "zerotier", "tailscale", "clash", "npcap", "isatap", "teredo", "pseudo",
    "wan miniport", "radmin", "hamachi", "wireguard", "openvpn", "tap-", "tun", "本地连接*",
    "local area connection*", "meta", "singbox", "sing-box", "v2ray",
)
# 采样间隔超过该值（页面隐藏后重新显示、监控暂停等）时，只重建基线，不报告速率
GAP_SECONDS = 6.0
METADATA_SECONDS = 4.0


def capture_counters():
    """主采集线程获取网卡快照，供同一帧的网络页复用。差分基线仍各自维护。"""
    counters = psutil.net_io_counters(pernic=True)
    sampler = _SHARED
    if sampler is not None:
        # 单次赋值发布完整快照，生产者和消费者都不修改 counters。
        sampler._snapshot = time.monotonic(), counters
    return counters


def traffic_delta(current, previous):
    if previous is None:
        return 0, 0
    # 计数器重置后的读数就是此段时间内的有效增量。
    sent = current.bytes_sent - previous.bytes_sent
    received = current.bytes_recv - previous.bytes_recv
    return (sent if sent >= 0 else current.bytes_sent,
            received if received >= 0 else current.bytes_recv)


def _is_gap(dt):
    if dt is None or dt <= 0:
        return True
    if dt <= GAP_SECONDS:
        return False
    # 10 秒刷新也是有效的连续采样，给调度抖动保留余量。
    from core.config import get_settings
    return dt > get_settings().refresh_ms / 1000 * 1.5


def adapter_kind(name: str) -> str:
    """按 Windows 网卡名称粗略判断类型：以太网 / WLAN / 蓝牙 / 蜂窝 / 虚拟 / 回环 / 其他。"""
    n = name.casefold()
    if "loopback" in n:
        return "回环"
    if "蓝牙" in n or "bluetooth" in n:
        return "蓝牙"
    if any(h in n for h in _VIRTUAL_HINTS):
        return "虚拟"
    if any(h in n for h in ("wlan", "wi-fi", "wifi", "wireless", "无线")):
        return "WLAN"
    if any(h in n for h in ("cellular", "mobile", "蜂窝", "手机网络")):
        return "蜂窝"
    if "以太网" in n or "ethernet" in n or n.startswith("eth") or "本地连接" in n:
        return "以太网"
    return "其他"


def _mac(value: str) -> str:
    mac = value.replace("-", ":").upper()
    return "" if not mac or set(mac) <= {"0", ":"} else mac


def _split_addresses(entries):
    ipv4, ipv6, mac = [], [], ""
    for a in entries:
        if a.family == socket.AF_INET:
            ipv4.append(a.address)
        elif a.family == socket.AF_INET6:
            ipv6.append(a.address.split("%", 1)[0])
        elif a.family == getattr(psutil, "AF_LINK", -1):
            mac = mac or _mac(a.address)
    # 全局地址优先，链路本地（fe80::）放后面
    ipv6.sort(key=lambda ip: ip.casefold().startswith("fe80"))
    return ipv4, ipv6, mac


class NetworkSampler:
    """按网卡计算实时速率与「本次会话」累计流量。

    累计量按每次采样的增量相加，计数器回绕或网卡重置时不会清零；两次采样间隔
    过长（``gap``）时速率记为 0，界面据此跳过这一帧，避免把长时间的平均值画成尖峰。
    """

    def __init__(self):
        self.previous = {}
        self.totals = {}
        self.time = None
        self.started = None
        self.gap = True
        self.interval = None
        self._snapshot = None
        self._metadata_at = None
        self._addresses = {}
        self._states = {}

    def _refresh_metadata(self, now):
        """地址和链路信息变化较慢。查询失败后下一帧重试。"""
        self._metadata_at = now
        try:
            self._addresses = psutil.net_if_addrs()
        except (OSError, psutil.Error):
            self._addresses = {}
            self._metadata_at = None
        try:
            self._states = psutil.net_if_stats()
        except (OSError, psutil.Error):
            self._states = {}
            self._metadata_at = None

    def sample(self):
        now = time.monotonic()
        snapshot = self._snapshot
        if (snapshot is not None and 0 <= now - snapshot[0] < .25
                and (self.time is None or snapshot[0] > self.time)):
            now, counters = snapshot
        else:
            counters = psutil.net_io_counters(pernic=True)
        dt = now - self.time if self.time is not None else None
        self.gap = _is_gap(dt)
        if (self.gap or self._metadata_at is None or now - self._metadata_at >= METADATA_SECONDS
                or counters.keys() != self.previous.keys()):
            self._refresh_metadata(now)
        if not self.gap:
            self.interval = dt if self.interval is None else self.interval * .7 + dt * .3
        if self.started is None:
            self.started = time.time()
        rows = []
        for name, c in counters.items():
            d_sent, d_recv = traffic_delta(c, self.previous.get(name))
            total = self.totals.setdefault(name, [0, 0])
            total[0] += d_sent
            total[1] += d_recv
            rate_dt = None if self.gap else max(dt, .001)
            state = self._states.get(name)
            ipv4, ipv6, mac = _split_addresses(self._addresses.get(name, []))
            kind = adapter_kind(name)
            rows.append(dict(
                name=name, kind=kind, virtual=kind in ("虚拟", "回环"),
                up=d_sent / rate_dt if rate_dt else 0, down=d_recv / rate_dt if rate_dt else 0,
                sent=total[0], received=total[1],
                active=bool(state and state.isup), speed=state.speed if state else 0,
                mtu=state.mtu if state else 0, ipv4=ipv4, ipv6=ipv6, mac=mac,
                addresses=", ".join(ipv4 + ipv6)))
        self.previous, self.time = counters, now
        for gone in set(self.totals) - set(counters):
            self.totals.pop(gone, None)
        rows.sort(key=lambda r: (not r["active"], KIND_ORDER.get(r["kind"], 9), r["name"].casefold()))
        return rows


def _address(a):
    if not a:
        return "—"
    return f"[{a.ip}]:{a.port}" if ":" in a.ip else f"{a.ip}:{a.port}"


def connections():
    """返回 [进程名, PID, 协议, 本地地址, 远端地址, 状态] 列表；状态为 psutil 的英文常量。"""
    try:
        rows = psutil.net_connections(kind="inet")
    except psutil.AccessDenied as exc:
        raise PermissionError("无法读取网络连接，请以管理员身份运行后重试") from exc
    names = {}
    result = []
    for c in rows:
        if c.pid not in names:
            try:
                names[c.pid] = psutil.Process(c.pid).name() if c.pid else "系统"
            except psutil.Error:
                names[c.pid] = "未知进程"
        result.append([names[c.pid], str(c.pid or "—"),
                       "TCP" if c.type == socket.SOCK_STREAM else "UDP",
                       _address(c.laddr), _address(c.raddr), c.status])
    return sorted(result, key=lambda r: (r[0].casefold(), r[3]))


# 会话级共享采样器：页面空闲被销毁重建后，「本次会话」累计流量与基线仍然保留
_SHARED = None


def shared_sampler():
    global _SHARED
    if _SHARED is None:
        _SHARED = NetworkSampler()
    return _SHARED
