"""Nebula Monitor · 星云监控 — Windows 性能监控与清理工具入口。"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow, resource_path
from ui import theme
from core.config import get_settings


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Nebula Monitor")
    app.setApplicationDisplayName("")   # 避免窗口标题被追加一遍程序名
    app.setOrganizationName("Nebula")
    app.setQuitOnLastWindowClosed(False)  # 关闭窗口不退出，托盘常驻
    app.setStyle("Fusion")               # 统一、轻量的绘制引擎
    app.setWindowIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))

    font = QFont("Microsoft YaHei UI")
    font.setPointSizeF(9.5)
    app.setFont(font)

    cfg = get_settings()
    app.setStyleSheet(theme.build_qss(cfg.accent, cfg.compact))

    window = MainWindow()
    if not cfg.start_minimized and "--minimized" not in sys.argv:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
