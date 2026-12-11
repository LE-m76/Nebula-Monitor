"""逐个页面测量构造耗时。"""
import os
import sys
import time
import traceback

os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
print("start", flush=True)

from PySide6.QtWidgets import QApplication
from ui import theme
from core.config import get_settings

app = QApplication([])
cfg = get_settings()
app.setStyleSheet(theme.build_qss(cfg.accent, cfg.compact))
print("app ready", flush=True)

mods = [
    ("ui.overview_page", "OverviewPage"),
    ("ui.process_page", "ProcessPage"),
    ("ui.clean_page", "CleanPage"),
    ("ui.optimize_page", "OptimizePage"),
    ("ui.tools_page", "ToolsPage"),
    ("ui.settings_page", "SettingsPage"),
]

for mod_name, cls_name in mods:
    t = time.perf_counter()
    try:
        mod = __import__(mod_name, fromlist=[cls_name])
        cls = getattr(mod, cls_name)
        w = cls()
        app.processEvents()
        print(f"{cls_name:16s} {time.perf_counter() - t:5.2f}s", flush=True)
        w.hide()
        w.deleteLater()
    except Exception:
        print(f"{cls_name} FAIL", flush=True)
        traceback.print_exc()
