"""离屏冒烟测试：实例化窗口、注入真实数据、逐页（浅色 + 深色）截图。

用法：python tools/smoke_test.py [输出目录]
输出 shot_<序号>_<页面>_<主题>.png，全部成功时打印 SMOKE OK。
"""
import os
import sys
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# offscreen 平台默认找不到系统字体，中文会显示成方框
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
# 用临时配置目录，避免测试改动真实的 settings.json（如 last_page）
import tempfile  # noqa: E402
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="nebula-smoke-")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from qfluentwidgets import setTheme, Theme  # noqa: E402

from core import sys_stats, gpu_stats  # noqa: E402
from ui import theme  # noqa: E402
from ui.main_window import MainWindow, PAGES  # noqa: E402

out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
os.makedirs(out_dir, exist_ok=True)

app = QApplication(sys.argv)
setTheme(Theme.LIGHT)
win = MainWindow()
# 离屏渲染不支持云母效果，开着会让背景变白、深色主题的文字看不清
win.setMicaEffectEnabled(False)
win.resize(1240, 820)
win.show()

state = {"n": 0, "errors": []}


def collect() -> dict:
    return {
        "cpu": sys_stats.collect_cpu(),
        "mem": sys_stats.collect_memory(),
        "io": sys_stats.collect_io(),
        "gpu": gpu_stats.collect_gpu(),
        "disks": sys_stats.collect_disks(),
        "sys": sys_stats.collect_system_info(),
    }


def shoot(suffix: str) -> None:
    # 遍历 PAGES 而不是 stackedWidget.count()：页面是懒加载的，
    # 按 count 遍历只会截到已创建的页面。
    for i, (name, *_rest) in enumerate(PAGES):
        try:
            win.goto(name)
            win.lazy[i].ensure()
            # 等切页滑入动画结束再截图
            deadline = time.monotonic() + 0.6
            while time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            # 离屏抓图时窗口背景是透明的，先垫一层主题底色
            shot = win.grab()
            canvas = QPixmap(shot.size())
            canvas.setDevicePixelRatio(shot.devicePixelRatio())
            canvas.fill(QColor(theme.BG))
            p = QPainter(canvas)
            p.drawPixmap(0, 0, shot)
            p.end()
            canvas.save(os.path.join(out_dir, f"shot_{i}_{name}_{suffix}.png"))
        except Exception:  # noqa: BLE001
            state["errors"].append(f"{name}/{suffix}\n{traceback.format_exc()}")


def feed() -> None:
    try:
        win._on_stats(collect())
    except Exception:  # noqa: BLE001
        state["errors"].append(traceback.format_exc())
    state["n"] += 1
    if state["n"] == 5:
        shoot("light")
        setTheme(Theme.DARK)
    elif state["n"] == 7:
        shoot("dark")
        if state["errors"]:
            print("SMOKE FAIL")
            for e in state["errors"]:
                print(e)
        else:
            print("SMOKE OK")
        win._quit()


timer = QTimer()
timer.timeout.connect(feed)
timer.start(300)
sys.exit(app.exec())
