"""On-demand network diagnostics, repair and public resolver measurements."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import json
import locale
import os
import re
import socket
import statistics
import struct
import subprocess
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from core.windows_tools import powershell

SPEED_SERVER = "https://speed.cloudflare.com"
DOWNLOAD_BYTES = 10_000_000
UPLOAD_BYTES = 2_000_000
# 慢速网络下不必等满 10 MB：超过该时长就按已收到的数据估算
DOWNLOAD_SECONDS = 12.0
RESOLVERS = (
    ("Cloudflare", "1.1.1.1", "1.0.0.1"),
    ("Google Public DNS", "8.8.8.8", "8.8.4.4"),
    ("Quad9", "9.9.9.9", "149.112.112.112"),
    ("阿里云公共 DNS", "223.5.5.5", "223.6.6.6"),
    ("腾讯 DNSPod", "119.29.29.29", "182.254.116.116"),
)
DNS_DOMAINS = ("www.microsoft.com", "www.github.com", "www.cloudflare.com")
DNS_TIMEOUT = 2.0
CONNECT_TEST = "http://www.msftconnecttest.com/connecttest.txt"


def _friendly(exc, action):
    """把网络异常转换成可读的中文说明。"""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason):
        return RuntimeError(f"{action}超时，网络可能较慢或被代理拦截")
    if isinstance(reason, socket.gaierror):
        return RuntimeError(f"{action}失败：无法解析测速服务器域名，请检查 DNS")
    if isinstance(exc, URLError) or isinstance(reason, OSError):
        return RuntimeError(f"{action}失败：无法连接 speed.cloudflare.com，请检查网络或代理设置")
    return RuntimeError(f"{action}失败：{exc}")


RATE_PREFIX = "\x00rate"   # 测速实时速率：\x00rate\t阶段\t瞬时Mbps\t百分比\t已传字节


def _on_rate(progress, phase, mbps, fraction, done_bytes):
    if progress is None:
        return
    progress("\t".join((RATE_PREFIX, phase, f"{mbps:.2f}",
                        "" if fraction is None else f"{fraction * 100:.1f}", str(done_bytes))))


class _UploadReader:
    """file-like 请求体：urllib 逐块读取，从而能实时统计已发送字节。"""

    def __init__(self, total, progress, clock=time.perf_counter):
        self.total = int(total)
        self._progress = progress
        self._clock = clock
        self.sent = 0
        self._buf = b"\0" * 65536
        self._t0 = clock()
        self._win_t = self._t0
        self._win_b = 0
        self._last = self._t0

    def __len__(self):
        return self.total

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.total - self.sent
        size = max(0, min(n, self.total - self.sent))
        data = b"\0" * size
        self.sent += size
        now = self._clock()
        if self.progress_enabled(now):
            inst = (self.sent - self._win_b) * 8 / max(now - self._win_t, 1e-6) / 1_000_000
            _on_rate(self._progress, "up", inst, self.sent / self.total if self.total else None, self.sent)
            self._win_t, self._win_b, self._last = now, self.sent, now
        return data

    def progress_enabled(self, now):
        return now - self._last >= 0.08 and self.sent > 0

    def final_mbps(self):
        return self.total * 8 / max(self._clock() - self._t0, 1e-6) / 1_000_000


def speed_test(*, progress=lambda message: None, opener=urlopen):
    """返回 (HTTPS 往返毫秒, 下载 Mbps, 上传 Mbps)。

    ``progress`` 除阶段文案外，还会收到 ``\\x00rate\\t阶段\\t瞬时Mbps\\t百分比\\t字节``
    形式的采样行（阶段为 down / up），供界面实时刷新。
    """
    headers = {"User-Agent": "Nebula Monitor", "Origin": SPEED_SERVER, "Cache-Control": "no-store"}
    clock = time.perf_counter

    def fetch(count, limit=None):
        request = Request(f"{SPEED_SERVER}/__down?bytes={count}",
                          headers={**headers, "Accept-Encoding": "identity"})
        start = clock()
        received = 0
        win_t, win_b, last = start, 0, start
        with opener(request, timeout=12) as response:
            while True:
                chunk = response.read(min(65536, count - received + 1))
                if not chunk:
                    break
                received += len(chunk)
                if received > count:
                    raise RuntimeError("测速服务返回的数据量异常")
                now = clock()
                if count and now - last >= 0.12:
                    inst = (received - win_b) * 8 / max(now - win_t, 1e-6) / 1_000_000
                    _on_rate(progress, "down", inst, received / count, received)
                    win_t, win_b, last = now, received, now
                elapsed = now - start
                if limit is not None and elapsed > limit:
                    if received < 256_000:
                        raise RuntimeError("下载测速超时，网络可能过慢")
                    return received, elapsed
        if received != count:
            raise RuntimeError("测速服务返回的数据量不完整")
        return received, max(clock() - start, 1e-6)

    try:
        progress("第 1 步，共 3 步：测量 HTTPS 往返时间…")
        latency = statistics.median(fetch(0)[1] for _ in range(3)) * 1000
        progress(f"第 2 步，共 3 步：下载测速数据…（往返 {latency:.0f} ms）")
        received, seconds = fetch(DOWNLOAD_BYTES, DOWNLOAD_SECONDS)
        download = received * 8 / seconds / 1_000_000
        progress(f"第 3 步，共 3 步：上传测速数据…（下载 {download:.1f} Mbps）")
        body = _UploadReader(UPLOAD_BYTES, progress)
        request = Request(f"{SPEED_SERVER}/__up", data=body,
                          headers={**headers, "Content-Type": "application/octet-stream",
                                   "Content-Length": str(UPLOAD_BYTES)}, method="POST")
        with opener(request, timeout=20) as response:
            response.read(1024)
        upload = body.final_mbps()
        _on_rate(progress, "done", 0.0, None, 0)
    except RuntimeError:
        raise
    except (OSError, URLError, ValueError) as exc:
        raise _friendly(exc, "测速") from exc
    return latency, download, upload


def run_ipconfig(*args):
    try:
        result = subprocess.run(["ipconfig.exe", *args], capture_output=True, timeout=25,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ipconfig 执行超时，请稍后重试") from exc
    message = (result.stdout + result.stderr).decode(locale.getpreferredencoding(False), errors="replace").strip()
    if result.returncode:
        raise RuntimeError(message or f"ipconfig 退出码 {result.returncode}")
    return message


def dhcp_adapters():
    script = r"""
$ErrorActionPreference = 'Stop'
$rows = @(Get-NetIPInterface -AddressFamily IPv4 | Where-Object {
    $_.ConnectionState -eq 'Connected' -and $_.Dhcp -eq 'Enabled'
} | Sort-Object InterfaceMetric | Select-Object -ExpandProperty InterfaceAlias -Unique)
ConvertTo-Json -InputObject $rows -Compress
"""
    return json.loads(powershell(script, timeout=20) or "[]")


def renew_dhcp(adapter):
    # ipconfig treats asterisks as a wildcard. Only exact, current DHCP adapters are accepted.
    if not adapter or "*" in adapter or "?" in adapter or adapter not in dhcp_adapters():
        raise ValueError("请选择当前已连接且使用 DHCP 的网卡")
    return run_ipconfig("/renew", adapter)


# ---------------------------------------------------------------- 诊断
def _decode(raw):
    return raw.decode(locale.getpreferredencoding(False), errors="replace")


def default_gateway():
    """读取 IPv4 默认路由中跃点数最小的网关（route print 与语言无关的列格式）。"""
    result = subprocess.run(["route.exe", "print", "-4", "0.0.0.0"], capture_output=True, timeout=10,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    best = None
    for line in _decode(result.stdout).splitlines():
        m = re.match(r"\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+\S+\s+(\d+)", line)
        if m and (best is None or int(m.group(2)) < best[1]):
            best = (m.group(1), int(m.group(2)))
    return best[0] if best else None


def ping(host, timeout_ms=1000):
    """返回往返毫秒数；不可达时返回 None。"""
    result = subprocess.run(["ping.exe", "-n", "1", "-w", str(timeout_ms), host], capture_output=True,
                            timeout=timeout_ms / 1000 + 5, creationflags=subprocess.CREATE_NO_WINDOW)
    text = _decode(result.stdout)
    if result.returncode or "TTL=" not in text.upper():
        return None
    m = re.search(r"[=<]\s*(\d+)\s*ms", text, re.IGNORECASE)
    return int(m.group(1)) if m else 0


def _check_gateway():
    try:
        gateway = default_gateway()
    except (OSError, subprocess.SubprocessError):
        gateway = None
    rows = [dict(name="IPv4 默认网关", result=gateway or "未找到 IPv4 默认路由", ok=bool(gateway))]
    if gateway:
        try:
            rtt = ping(gateway)
        except (OSError, subprocess.SubprocessError):
            rtt = None
        rows.append(dict(name="网关连通性", ok=rtt is not None,
                         result=f"可达 · {rtt} ms" if rtt is not None else "无响应（部分路由器会屏蔽 ping）"))
    return rows


def _check_dns():
    start = time.perf_counter()
    try:
        socket.getaddrinfo("www.microsoft.com", 443, type=socket.SOCK_STREAM)
    except OSError:
        return dict(name="系统 DNS", result="域名解析失败", ok=False)
    return dict(name="系统 DNS", result=f"解析成功 · {(time.perf_counter() - start) * 1000:.0f} ms", ok=True)


def _check_internet():
    body = None
    for _attempt in range(2):  # 首次请求偶尔因冷启动 / 代理握手失败，重试一次
        start = time.perf_counter()
        try:
            with urlopen(Request(CONNECT_TEST, headers={"User-Agent": "Nebula Monitor"}), timeout=5) as response:
                body = response.read(64)
            break
        except (OSError, URLError):
            continue
    if body is None:
        return dict(name="互联网访问", result="无法访问互联网", ok=False)
    if not body.startswith(b"Microsoft Connect Test"):
        return dict(name="互联网访问", result="响应异常，可能需要先登录网络", ok=False)
    return dict(name="互联网访问", result=f"正常 · {(time.perf_counter() - start) * 1000:.0f} ms", ok=True)


def diagnose():
    """返回 [{name, result, ok}]：默认网关、网关连通性、系统 DNS、互联网访问。"""
    with ThreadPoolExecutor(max_workers=3) as executor:
        jobs = [executor.submit(_check_gateway), executor.submit(_check_dns), executor.submit(_check_internet)]
        rows = []
        for job, name in zip(jobs, ("IPv4 默认网关", "系统 DNS", "互联网访问")):
            try:
                value = job.result(timeout=15)
            except FutureTimeout:
                value = dict(name=name, result="检测超时", ok=False)
            rows.extend(value if isinstance(value, list) else [value])
    return rows


DIAG_STAGES = (
    ("IPv4 默认网关", "读取本机路由表中的默认网关地址"),
    ("网关连通性", "向默认网关发送一次 ICMP 探测"),
    ("系统 DNS", "解析 www.microsoft.com 验证域名解析"),
    ("互联网访问", "请求 Microsoft 连通性测试页面"),
)


def diagnose_stream(step=None, should_stop=None):
    """顺序执行诊断（供弹窗逐项播放动画），每得到一条结果就回调 ``step(row)``。

    ``should_stop`` 返回 True 时提前结束（用户关掉弹窗）。
    """
    rows = []
    for fn in (_check_gateway, _check_dns, _check_internet):
        if should_stop is not None and should_stop():
            break
        value = fn()
        for row in (value if isinstance(value, list) else [value]):
            rows.append(row)
            if step is not None:
                step(row)
    return rows


# ---------------------------------------------------------------- DNS 测速
def _dns_query(server, domain, timeout=DNS_TIMEOUT):
    """直接向 server:53 发送 A 记录查询，返回往返毫秒；失败返回 None。"""
    ident = int.from_bytes(os.urandom(2), "big")
    question = b"".join(bytes([len(part)]) + part.encode("ascii") for part in domain.split(".")) + b"\0"
    packet = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + question + struct.pack(">HH", 1, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        start = time.perf_counter()
        try:
            sock.sendto(packet, (server, 53))
            while True:
                data, _ = sock.recvfrom(1500)
                if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == ident:
                    break
        except OSError:
            return None
        elapsed = (time.perf_counter() - start) * 1000
    flags, _qd, answers = struct.unpack(">HHH", data[2:8])
    return elapsed if flags & 0x000F == 0 and answers > 0 else None


def _measure_resolver(provider):
    name, primary, secondary = provider
    times = [t for t in (_dns_query(primary, domain) for domain in DNS_DOMAINS) if t is not None]
    return name, primary, secondary, len(times), statistics.median(times) if times else None


def rank_dns(progress=None):
    """返回 [(名称, 首选, 备用, 成功次数, 中位延迟 ms | None)]，按成功次数与延迟排序。"""
    if progress:
        progress(f"正在向 {len(RESOLVERS)} 个公共 DNS 各发送 {len(DNS_DOMAINS)} 次查询…")
    with ThreadPoolExecutor(max_workers=len(RESOLVERS)) as executor:
        rows = list(executor.map(_measure_resolver, RESOLVERS))
    return sorted(rows, key=lambda row: (-row[3], row[4] if row[4] is not None else float("inf")))
