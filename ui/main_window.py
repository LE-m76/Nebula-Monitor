"""主窗口：图标导航栏、顶栏、页面栈、托盘常驻与性能门控。"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt, QTimer, QEvent, QSize
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QPushButton, QToolButton,
    QStackedWidget, QSystemTrayIcon, QMenu, QApplication, QLabel, QMessageBox,
)

from ui import theme
from ui.widgets import make_icon
from workers.poller import StatsPoller
from core.config import get_settings
from core import memory_cleaner
from .overview_page import OverviewPage
from .process_page import ProcessPage
from .clean_page import CleanPage
from .optimize_page import OptimizePage
from .tools_page import ToolsPage
from .settings_page import SettingsPage


def resource_path(relative: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, relative)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, relative)


NAV = [
    ("overview", "概览", "系统概览", "实时查看 CPU、显卡、内存与磁盘状态"),
    ("process", "进程", "进程管理", "查看资源占用，搜索并结束进程"),
    ("clean", "清理", "清理", "释放内存，清理临时与缓存文件"),
    ("optimize", "优化", "系统优化", "一键优化与电源计划管理"),
    ("tools", "工具", "实用工具", "图片格式批量转换"),
    ("settings", "设置", "设置", "采集、托盘、清理与界面偏好"),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = get_settings()
        self.setWindowTitle("Nebula Monitor · 星云监控")
        self.setWindowIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))
        self.resize(1180, 780)
        self.setMinimumSize(1000, 680)

        self._paused = False
        self._tick = 0

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_rail())

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)
        right_lay.addWidget(self._build_topbar())

        self.stack = QStackedWidget()
        self.overview = OverviewPage()
        # 其余页面按需创建：只打开概览时不必付出全部构造成本
        self.pages: list = [self.overview, None, None, None, None, None]
        self.stack.addWidget(self.overview)
        right_lay.addWidget(self.stack, 1)
        root.addWidget(right, 1)

        self.poller = StatsPoller(interval_ms=self.cfg.refresh_ms)
        self.poller.stats_ready.connect(self._on_stats)
        self.poller.start()

        self.tray = None
        self._init_tray()
        self._apply_settings()

        idx = self.cfg.last_page
        self._switch_page(idx if 0 <= idx < len(self.pages) else 0)

        if self.cfg.start_minimized:
            self.hide()

    # ---------- 页面 ----------
    _PAGE_CLASSES = (ProcessPage, CleanPage, OptimizePage, ToolsPage, SettingsPage)

    def _page_at(self, idx: int):
        page = self.pages[idx]
        if page is None:
            page = self._PAGE_CLASSES[idx - 1]()
            self.pages[idx] = page
            self.stack.insertWidget(idx, page)
            if idx == 5:
                page.on_changed = self._apply_settings
        return page

    # ---------- 导航栏 ----------
    def _build_rail(self) -> QWidget:
        rail = QWidget()
        rail.setObjectName("Rail")
        rail.setFixedWidth(86)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(9, 16, 9, 14)
        lay.setSpacing(4)

        logo = QLabel()
        logo.setPixmap(
            QIcon(resource_path(os.path.join("assets", "app.png")))
            .pixmap(QSize(34, 34))
        )
        logo.setAlignment(Qt.AlignCenter)
        logo.setStyleSheet("background: transparent; padding: 2px 0 12px;")
        lay.addWidget(logo)

        self.nav_buttons: list[QToolButton] = []
        for i, (icon, short, _title, _sub) in enumerate(NAV):
            btn = QToolButton()
            btn.setObjectName("RailItem")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setIcon(make_icon(icon, theme.RAIL_TEXT, 24))
            btn.setIconSize(QSize(22, 22))
            btn.setText(short)
            btn.setFixedHeight(60)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=i: self._switch_page(k))
            lay.addWidget(btn)
            self.nav_buttons.append(btn)

        lay.addStretch(1)

        ver = QLabel("v2.0")
        ver.setAlignment(Qt.AlignCenter)
        ver.setStyleSheet(
            f"color:#4A5768; font-size:10px; background:transparent;"
        )
        lay.addWidget(ver)
        return rail

    # ---------- 顶栏 ----------
    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(74)
        bar.setStyleSheet(
            f"background:{theme.BG}; border-bottom:1px solid {theme.BORDER};"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(22, 12, 22, 10)
        lay.setSpacing(10)

        box = QVBoxLayout()
        box.setSpacing(2)
        self.title = QLabel("系统概览")
        self.title.setObjectName("PageTitle")
        self.title.setStyleSheet("background: transparent;")
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("PageSub")
        self.subtitle.setStyleSheet("background: transparent;")
        box.addWidget(self.title)
        box.addWidget(self.subtitle)
        lay.addLayout(box)
        lay.addStretch(1)

        self.live = QLabel("● 实时")
        self.live.setStyleSheet(
            f"color:{theme.GREEN}; font-size:11.5px; font-weight:700;"
            "background: transparent;"
        )
        lay.addWidget(self.live)

        self.pause_btn = QPushButton()
        self.pause_btn.setObjectName("Ghost")
        self.pause_btn.setIcon(make_icon("pause", theme.TEXT_SUB, 18))
        self.pause_btn.setToolTip("暂停 / 继续采集")
        self.pause_btn.setFixedSize(34, 34)
        self.pause_btn.clicked.connect(self._toggle_pause)
        lay.addWidget(self.pause_btn)

        self.quick_clean = QPushButton("快速清理内存")
        self.quick_clean.clicked.connect(self._quick_clean)
        lay.addWidget(self.quick_clean)

        self.toast = QLabel("")
        self.toast.setStyleSheet(
            f"background:{theme.GREEN_SOFT}; color:{theme.GREEN}; border-radius:9px;"
            "padding:5px 10px; font-size:11.5px; font-weight:700;"
        )
        self.toast.hide()
        lay.addWidget(self.toast)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.toast.hide)
        return bar

    # ---------- 页面 ----------
    def _switch_page(self, idx: int) -> None:
        self.nav_buttons[idx].setChecked(True)
        self._page_at(idx)
        self.stack.setCurrentIndex(idx)
        icon, _short, title, sub = NAV[idx]
        self.title.setText(title)
        self.subtitle.setText(sub)
        # 选中项图标提亮
        for i, btn in enumerate(self.nav_buttons):
            color = "#FFFFFF" if i == idx else theme.RAIL_TEXT
            btn.setIcon(make_icon(NAV[i][0], color, 24))

        # 进程 / 清理页在各自 showEvent 中异步加载，避免切页卡顿
        self.cfg.last_page = idx
        self.cfg.save()

    # ---------- 数据 ----------
    def _on_stats(self, data: dict) -> None:
        if self._paused:
            return

        # 托盘提示始终更新（成本极低）
        if self.tray is not None:
            disk = data["disks"][0].percent if data["disks"] else 0
            self.tray.setToolTip(
                f"Nebula Monitor\nCPU {data['cpu'].percent:.0f}%　"
                f"内存 {data['mem'].percent:.0f}%　磁盘 {disk:.0f}%"
            )

        hidden = not self.isVisible()
        if hidden and self.cfg.pause_when_hidden:
            return

        # 概览始终更新（控件复用，成本极低），保证曲线连续不分页丢失
        self.overview.update_data(data)
        if self.stack.currentIndex() in (0, 2):
            clean = self.pages[2]
            if clean is not None:
                clean.refresh_memory(
                    data["mem"].percent,
                    data["mem"].used_bytes,
                    data["mem"].total_bytes,
                )

        # 自动内存清理
        mem_percent = data["mem"].percent
        if (self.cfg.auto_clean_memory
                and mem_percent >= self.cfg.auto_clean_threshold
                and self._tick % 8 == 0):
            try:
                memory_cleaner.clean_memory(self.cfg)
                if self.cfg.auto_clean_notify and self.tray is not None:
                    self.tray.showMessage(
                        "Nebula Monitor",
                        f"内存占用达 {mem_percent:.0f}%，已自动清理。",
                        QSystemTrayIcon.Information, 2000,
                    )
            except Exception:
                pass
        self._tick += 1

    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        self.pause_btn.setIcon(
            make_icon("play" if self._paused else "pause", theme.TEXT_SUB, 18)
        )
        if self._paused:
            self.live.setText("● 已暂停")
            self.live.setStyleSheet(
                f"color:{theme.AMBER}; font-size:11.5px; font-weight:700;"
                "background: transparent;"
            )
        else:
            self.live.setText("● 实时")
            self.live.setStyleSheet(
                f"color:{theme.GREEN}; font-size:11.5px; font-weight:700;"
                "background: transparent;"
            )

    def _show_toast(self, text: str) -> None:
        self.toast.setText(text)
        self.toast.show()
        self._toast_timer.start(2600)

    def _quick_clean(self) -> None:
        try:
            result = memory_cleaner.clean_memory(self.cfg)
            text = f"已释放内存 {result['freed_bytes'] / 1048576:.0f} MB"
        except Exception as exc:  # noqa: BLE001
            text = f"清理失败：{exc.__class__.__name__}"
        if self.tray is not None and self.cfg.show_tray_notification:
            self.tray.showMessage("Nebula Monitor", text,
                                  QSystemTrayIcon.Information, 1800)
        if self.isVisible():
            self._show_toast(text)

    # ---------- 设置 ----------
    def _apply_settings(self) -> None:
        self.cfg = get_settings()
        QApplication.instance().setStyleSheet(
            theme.build_qss(self.cfg.accent, self.cfg.compact)
        )
        self.setWindowOpacity(self.cfg.window_opacity / 100.0)
        self.poller.set_interval(self.cfg.refresh_ms)
        self.overview.set_animated(self.cfg.animations)
        for sp in (self.overview.cpu_spark, self.overview.gpu_spark):
            sp.set_capacity(self.cfg.history_points)
        self.live.setText(
            f"● 实时 · {self.cfg.refresh_ms / 1000:.1f}s"
            if not self._paused else "● 已暂停"
        )
        if self.tray is not None:
            if self.cfg.tray_show:
                self.tray.show()
            else:
                self.tray.hide()

    # ---------- 托盘 ----------
    def _init_tray(self) -> None:
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                self.tray = None
                return
            self.tray = QSystemTrayIcon(self)
            self.tray.setIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))
            self.tray.setToolTip("Nebula Monitor")

            menu = QMenu()
            act_show = QAction("显示主窗口", self)
            act_show.triggered.connect(self._show_window)
            act_clean = QAction("快速清理内存", self)
            act_clean.triggered.connect(self._quick_clean)
            act_pause = QAction("暂停监控", self)
            act_pause.triggered.connect(self._toggle_pause)
            act_quit = QAction("退出", self)
            act_quit.triggered.connect(self._quit)
            menu.addAction(act_show)
            menu.addAction(act_clean)
            menu.addAction(act_pause)
            menu.addSeparator()
            menu.addAction(act_quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self._tray_activated)

            if self.cfg.tray_show:
                self.tray.show()
        except Exception:
            self.tray = None

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self._show_window()
        elif reason == QSystemTrayIcon.Trigger and self.cfg.tray_click_toggle:
            if self.isVisible():
                self.hide()
            else:
                self._show_window()
        elif reason == QSystemTrayIcon.Trigger:
            self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            if self.cfg.minimize_to_tray and self.tray is not None:
                QTimer.singleShot(0, self._hide_with_notice)
        super().changeEvent(event)

    def _hide_with_notice(self) -> None:
        self.hide()
        if self.cfg.show_tray_notification and self.tray is not None:
            self.tray.showMessage(
                "Nebula Monitor", "已最小化到托盘，后台继续监控。",
                QSystemTrayIcon.Information, 1600,
            )

    def closeEvent(self, event) -> None:
        if self.cfg.close_to_tray and self.tray is not None and self.tray.isVisible():
            event.ignore()
            self._hide_with_notice()
        else:
            self._quit()

    def _quit(self) -> None:
        try:
            self.poller.stop()
            self.poller.wait(1200)
        finally:
            if self.tray is not None:
                self.tray.hide()
            QApplication.quit()
