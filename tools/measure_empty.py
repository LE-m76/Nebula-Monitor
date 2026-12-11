import os
import time

os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
from PySide6.QtWidgets import QApplication, QWidget, QLabel, QVBoxLayout

from ui import theme
from core.config import get_settings

app = QApplication([])
cfg = get_settings()
app.setStyleSheet(theme.build_qss(cfg.accent, cfg.compact))

for i in range(2):
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.addWidget(QLabel("hello"))
    t = time.perf_counter()
    w.resize(600, 400)
    w.show()
    print("empty show", i, round(time.perf_counter() - t, 2), flush=True)
    app.processEvents()
    w.close()
