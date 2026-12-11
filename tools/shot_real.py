"""真实平台截图：注入多轮数据后逐页抓图，用于人工核对布局。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

from ui.main_window import MainWindow
from ui import theme
from core import sys_stats, gpu_stats
from core.config import get_settings

app = QApplication(sys.argv)
app.setStyle("Fusion")
cfg = get_settings()
cfg.pause_when_hidden = False
cfg.start_minimized = False
cfg.last_page = 0
app.setStyleSheet(theme.build_qss(cfg.accent, cfg.compact))

win = MainWindow()
win.resize(1180, 820)
win.show()
win._switch_page(0)

state = {"n": 0}


def feed():
    win._on_stats({
        "cpu": sys_stats.collect_cpu(),
        "mem": sys_stats.collect_memory(),
        "gpu": gpu_stats.collect_gpu(),
        "disks": sys_stats.collect_disks(),
        "sys": sys_stats.collect_system_info(),
    })
    state["n"] += 1
    if state["n"] < 8:
        return
    timer.stop()
    for i in range(win.stack.count()):
        win._switch_page(i)
        app.processEvents()
        win.grab().save(os.path.join(os.path.dirname(__file__), f"real_{i}.png"))
    print("SHOTS OK", flush=True)
    win._quit()


timer = QTimer()
timer.timeout.connect(feed)
timer.start(500)
sys.exit(app.exec())
