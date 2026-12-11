"""Nebula Monitor · 星云监控 — Windows 性能监控与清理工具入口。"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

_INSTANCE_KEY = "NebulaMonitor.SingleInstance"


def _notify_running_instance() -> bool:
    """若已有实例在运行，通知它显示窗口并返回 True。"""
    sock = QLocalSocket()
    sock.connectToServer(_INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def main() -> int:
    if '--self-test' in sys.argv:
        from core.selftest import run
        index = sys.argv.index('--self-test')
        destination = sys.argv[index+1] if index+1<len(sys.argv) else os.path.join(os.getcwd(),'self-test')
        return run(destination)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Nebula Monitor")
    app.setApplicationDisplayName("")   # 避免窗口标题被追加一遍程序名
    app.setOrganizationName("Nebula")
    app.setQuitOnLastWindowClosed(False)  # 关闭窗口不退出，托盘常驻

    # ---- 单实例：第二次启动只唤起已有窗口 ----
    if _notify_running_instance():
        return 0
    QLocalServer.removeServer(_INSTANCE_KEY)
    server = QLocalServer()
    server.listen(_INSTANCE_KEY)

    # 导入放在单实例检查之后，第二个实例无需加载整套界面
    from qfluentwidgets import setThemeColor
    from PySide6.QtGui import QColor
    from core.config import get_settings
    from ui.main_window import MainWindow, resource_path, apply_theme_mode

    app.setWindowIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))
    font = QFont("Microsoft YaHei UI")
    font.setPointSizeF(9.5)
    app.setFont(font)

    cfg = get_settings()
    setThemeColor(QColor(cfg.accent), save=False)
    apply_theme_mode(cfg.theme_mode)

    window = MainWindow()

    def _on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.readyRead.connect(lambda: (conn.readAll(), window._show_window()))
            conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(_on_new_connection)

    if not cfg.start_minimized and "--minimized" not in sys.argv:
        window.show()
    code = app.exec()
    server.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
