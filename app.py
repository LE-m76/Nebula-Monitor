"""Nebula Monitor · 星云监控 — Windows 性能监控与清理工具入口。"""
from __future__ import annotations

import os
import sys

if __name__ == "__main__" and sys.argv[1:] == ["--offline-worker"]:
    from core.offline_translation import run_worker
    sys.exit(run_worker())

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

_INSTANCE_KEY = "NebulaMonitor.SingleInstance"


def _notify_running_instance() -> bool:
    """若确有实例在运行，通知它显示窗口并返回 True。

    仅凭 connect 成功不足以下结论：异常退出可能留下同名管道，
    因此必须收到对端回的 pong 才认定为真实例。
    """
    sock = QLocalSocket()
    sock.connectToServer(_INSTANCE_KEY)
    if not sock.waitForConnected(300):
        return False
    sock.write(b"ping")
    sock.flush()
    sock.waitForBytesWritten(300)
    if not sock.waitForReadyRead(500):
        sock.abort()
        return False
    reply = bytes(sock.readAll()).strip()
    sock.disconnectFromServer()
    return reply == b"pong"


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
    if not server.listen(_INSTANCE_KEY):
        # 端口被占但未响应，退化处理：清理后重试一次
        QLocalServer.removeServer(_INSTANCE_KEY)
        server.listen(_INSTANCE_KEY)

    # 导入放在单实例检查之后，第二个实例无需加载整套界面
    from qfluentwidgets import setThemeColor
    from PySide6.QtGui import QColor
    from core.config import get_settings
    from ui.main_window import MainWindow, resource_path, apply_theme_mode

    app.setWindowIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))
    from PySide6.QtGui import QPixmapCache
    QPixmapCache.setCacheLimit(512)          # 位图缓存上限 512 KB，常驻内存更可控
    font = QFont("Microsoft YaHei UI")
    font.setPointSizeF(9.5)
    app.setFont(font)

    cfg = get_settings()
    setThemeColor(QColor(cfg.accent), save=False)
    apply_theme_mode(cfg.theme_mode)

    window = MainWindow()

    def _on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is None:
            return

        def _handle() -> None:
            data = bytes(conn.readAll())
            if b"ping" in data:
                conn.write(b"pong")
                conn.flush()
            window._show_window()

        conn.readyRead.connect(_handle)
        conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(_on_new_connection)

    if not cfg.start_minimized and "--minimized" not in sys.argv:
        window.show()
    code = app.exec()
    server.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
