"""离屏冒烟测试：实例化窗口、注入数据、逐页截图。"""
import os
import sys
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

from ui.main_window import MainWindow
from core import sys_stats, gpu_stats

app = QApplication(sys.argv)
app.setStyle("Fusion")
win = MainWindow()
win.resize(1180, 800)
win.show()

state = {"n": 0}


def feed():
    data = {
        "cpu": sys_stats.collect_cpu(),
        "mem": sys_stats.collect_memory(),
        "gpu": gpu_stats.collect_gpu(),
        "disks": sys_stats.collect_disks(),
        "sys": sys_stats.collect_system_info(),
    }
    win._on_stats(data)
    state["n"] += 1
    if state["n"] >= 4:
        out_dir = os.path.dirname(__file__)
        for i in range(win.stack.count()):
            win._switch_page(i)
            app.processEvents()
            pix = win.grab()
            pix.save(os.path.join(out_dir, f"shot_{i}.png"))
        print("SMOKE OK")
        app.quit()


timer = QTimer()
timer.timeout.connect(feed)
timer.start(260)

sys.exit(app.exec())
