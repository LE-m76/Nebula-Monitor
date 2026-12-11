import os
import sys
import time

os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
from PySide6.QtWidgets import QApplication

from ui import theme
from core.config import get_settings

use_qss = "--no-qss" not in sys.argv
app = QApplication([])
cfg = get_settings()
if use_qss:
    app.setStyleSheet(theme.build_qss(cfg.accent, cfg.compact))

from ui.overview_page import OverviewPage

t = time.perf_counter()
w = OverviewPage()
print("construct", round(time.perf_counter() - t, 2), flush=True)
t = time.perf_counter()
w.resize(1000, 780)
w.show()
print("show", round(time.perf_counter() - t, 2), "qss=", use_qss, flush=True)
app.processEvents()
w.close()
