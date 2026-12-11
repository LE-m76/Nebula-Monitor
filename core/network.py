"""Per-adapter throughput and connection snapshots, kept separate from overview baselines."""
import socket
import time
import psutil


class NetworkSampler:
    def __init__(self):
        self.previous = {}
        self.started = {}
        self.time = None

    def sample(self):
        now = time.monotonic()
        counters = psutil.net_io_counters(pernic=True)
        addresses = psutil.net_if_addrs()
        states = psutil.net_if_stats()
        rows = []
        for name, c in counters.items():
            old = self.previous.get(name, c)
            dt = max(now - self.time, .001) if self.time else 1
            baseline = self.started.setdefault(name, (c.bytes_sent, c.bytes_recv))
            state = states.get(name)
            rows.append(dict(name=name, up=max(0, c.bytes_sent-old.bytes_sent)/dt,
                             down=max(0, c.bytes_recv-old.bytes_recv)/dt,
                             sent=max(0, c.bytes_sent-baseline[0]), received=max(0, c.bytes_recv-baseline[1]),
                             active=bool(state and state.isup), speed=state.speed if state else 0,
                             addresses=", ".join(a.address for a in addresses.get(name, [])
                                                 if a.family in (socket.AF_INET, socket.AF_INET6))))
        self.previous, self.time = counters, now
        return rows


def connections():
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
        def address(a):
            return f"{a.ip}:{a.port}" if a else "—"
        result.append([names[c.pid], str(c.pid or "—"),
                       "TCP" if c.type == socket.SOCK_STREAM else "UDP",
                       address(c.laddr), address(c.raddr), c.status])
    return sorted(result, key=lambda r: (r[0].casefold(), r[3]))
