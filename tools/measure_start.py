"""测量启动各阶段耗时。"""
import os
import time

os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
t0 = time.perf_counter()

from PySide6.QtWidgets import QApplication
t1 = time.perf_counter()

from ui.main_window import MainWindow
from ui import theme
from core.config import get_settings
t2 = time.perf_counter()

app = QApplication([])
cfg = get_settings()
app.setStyleSheet(theme.build_qss(cfg.accent, cfg.compact))
t3 = time.perf_counter()

win = MainWindow()
t4 = time.perf_counter()
win.show()
t4b = time.perf_counter()
app.processEvents()
t5 = time.perf_counter()

print(f"import Qt      {t1 - t0:5.2f}s")
print(f"import modules {t2 - t1:5.2f}s")
print(f"QApplication   {t3 - t2:5.2f}s")
print(f"MainWindow     {t4 - t3:5.2f}s")
print(f"show           {t4b - t4:5.2f}s")
print(f"events         {t5 - t4b:5.2f}s")
print(f"total          {t5 - t0:5.2f}s")
win._quit()
