import time
import psutil

for attrs in (["pid", "name"], ["pid", "name", "memory_info"], ["pid", "name", "cpu_percent"], ["pid", "name", "memory_info", "cpu_percent"]):
    t = time.perf_counter()
    n = len(list(psutil.process_iter(attrs)))
    print(attrs, round(time.perf_counter() - t, 2), n, flush=True)
