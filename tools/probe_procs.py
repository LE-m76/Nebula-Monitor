import time
import psutil

t = time.perf_counter()
psutil.cpu_percent(None, percpu=True)
rows = [p.info for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"])]
print("iter", round(time.perf_counter() - t, 2), len(rows))

t = time.perf_counter()
rows = [p.info for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"])]
print("iter2", round(time.perf_counter() - t, 2), len(rows))
