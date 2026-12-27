"""主窗口：Fluent 风格侧边导航、标题栏状态区、托盘常驻、告警与自动清理。"""
from __future__ import annotations

import os
import sys
import time

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QThread, QTimer
from PySide6.QtGui import QIcon, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QWidget, QDialog, QVBoxLayout, QHBoxLayout, QSystemTrayIcon, QApplication,
)
from qfluentwidgets import (
    FluentWindow, NavigationItemPosition, FluentIcon as FIF, RoundMenu, Action,
    TransparentToolButton, PillPushButton, PushButton, CaptionLabel, setTheme, Theme,
    setThemeColor, qconfig, isDarkTheme, ToolTipFilter, ToolTipPosition,
)

from core.config import get_settings
from core import memory_cleaner
from core.sys_stats import fmt_bytes
from workers.poller import StatsPoller
from ui import theme
from ui.bluetooth_monitor import BluetoothMonitor
from ui.common import TaskWorker, notify


def resource_path(relative: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, relative)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, relative)


# (objectName, 图标, 导航文字, 页面类的导入路径)
PAGES = [
    ("overview", FIF.HOME, "系统概览", "ui.overview_page:OverviewPage"),
    ("process", FIF.APPLICATION, "进程管理", "ui.process_page:ProcessPage"),
    ("network", FIF.WIFI, "网络", "ui.network_page:NetworkPage"),
    ("devices", FIF.BLUETOOTH, "设备", "ui.device_page:DevicePage"),
    ("battery", FIF.LEAF, "电池管理", "ui.battery_page:BatteryPage"),
    ("hardware", FIF.IOT, "硬件信息", "ui.hardware_page:HardwarePage"),
    ("storage", FIF.FOLDER, "空间分析", "ui.storage_page:StoragePage"),
    ("history", FIF.HISTORY, "历史记录", "ui.history_page:HistoryPage"),
    ("startup", FIF.POWER_BUTTON, "启动项", "ui.startup_page:StartupPage"),
    ("clean", FIF.BROOM, "清理", "ui.clean_page:CleanPage"),
    ("optimize", FIF.SPEED_HIGH, "系统优化", "ui.optimize_page:OptimizePage"),
    ("tools", FIF.DEVELOPER_TOOLS, "实用工具", "ui.utilities_page:UtilitiesPage"),
    ("settings", FIF.SETTING, "设置", "ui.settings_page:SettingsPage"),
]

# 侧栏分组：键为每组第一个页面
NAV_GROUPS = {
    "overview": "监控",
    "devices": "设备与硬件",
    "storage": "系统维护",
    "tools": "工具",
}


def apply_theme_mode(mode: str) -> None:
    target = {"light": Theme.LIGHT, "dark": Theme.DARK}.get(mode)
    if target is None:
        scheme = QApplication.styleHints().colorScheme()
        target = {Qt.ColorScheme.Light: Theme.LIGHT,
                  Qt.ColorScheme.Dark: Theme.DARK}.get(scheme, Theme.AUTO)
    if qconfig.themeMode.value != target:
        setTheme(target, save=False, lazy=True)


class _NoTipFilter(QObject):
    """吞掉导航按钮的悬停提示：折叠导航的气泡会在切页时留下残影。"""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.ToolTip:
            from PySide6.QtWidgets import QToolTip
            QToolTip.hideText()
            return True
        return False


def running_workers(root: QWidget) -> set[QThread]:
    """统一检查 Qt 子线程和页面持有的无父对象任务，涵盖批量图片转换。"""
    threads = set(root.findChildren(QThread))
    for widget in [root, *root.findChildren(QWidget)]:
        for attr in ("_tasks", "_workers", "_detail_workers"):
            threads.update(getattr(widget, attr, ()) or ())
        for attr in ("_worker", "_job"):
            worker = getattr(widget, attr, None)
            if isinstance(worker, QThread):
                threads.add(worker)
    return {thread for thread in threads if isinstance(thread, QThread) and thread.isRunning()}


class LazyPage(QWidget):
    """占位容器：第一次显示时才导入并构造真实页面，降低启动成本。"""

    def __init__(self, name: str, target: str, on_created=None, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        self._target = target
        self._on_created = on_created
        self.page = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

    def ensure(self):
        if self.page is None:
            module, cls = self._target.split(":")
            mod = __import__(module, fromlist=[cls])
            self.page = getattr(mod, cls)(parent=self)
            self.layout().addWidget(self.page)
            if self._on_created:
                self._on_created(self.page)
        return self.page

    def showEvent(self, event) -> None:
        self.last_seen = time.monotonic()
        self.ensure()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self.last_seen = time.monotonic()
        super().hideEvent(event)

    def busy(self) -> bool:
        """页面是否有后台任务或需要常驻的状态（计时、保持唤醒、快捷键等）。"""
        page = self.page
        if page is None:
            return False
        hook = getattr(page, "can_release", None)
        if callable(hook):
            try:
                if not hook():
                    return True
            except Exception:
                return True
        return bool(running_workers(page))

    def release(self) -> bool:
        """销毁闲置页面以回收内存；下次显示时会重新创建。"""
        if self.page is None or self.isVisible() or self.busy():
            return False
        page, self.page = self.page, None
        if hasattr(page, "shutdown"):
            try:
                page.shutdown()
            except Exception:
                pass
        self.layout().removeWidget(page)
        page.hide()
        page.setParent(None)
        page.deleteLater()
        return True


class LiveChip(QWidget):
    """标题栏上的采集状态：绿点 + 「实时 · 1.5s」/ 琥珀色「已暂停」。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.dot = CaptionLabel("●")
        self.text = CaptionLabel("实时")
        lay.addWidget(self.dot)
        lay.addWidget(self.text)
        self.set_state(True, 1500)

    def set_state(self, live: bool, interval_ms: int) -> None:
        if live:
            c = QColor("#16A34A")
            self.text.setText(f"实时 · {interval_ms / 1000:.1f}s")
        else:
            c = QColor("#D97706")
            self.text.setText("已暂停")
        self.dot.setTextColor(c, c)
        self.text.setTextColor(c, c)


class MainWindow(FluentWindow):
    def __init__(self):
        super().__init__()
        self.cfg = get_settings()
        self._paused = False
        self._quitting = False
        self._closing = False
        self._last_auto_clean = 0.0
        self._alert_last: dict[str, float] = {}
        self._alert_since: dict[str, float] = {}
        self.floating = None
        self._capture = None
        self._global_capture_key = None
        self._local_capture_key = QShortcut(QKeySequence("Ctrl+Alt+Q"), self,
                                            activated=self.start_screen_translation)
        self.bluetooth = BluetoothMonitor(self)
        self.bluetooth.alert.connect(self._low_battery)
        self._workers: list[TaskWorker] = []
        self._last_data: dict | None = None

        self.setWindowTitle("Nebula Monitor · 星云监控")
        self.setWindowIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))
        # ---- 页面 ----
        self.lazy: list[LazyPage] = []
        self._hidden_since: float | None = None
        for i, (name, icon, text, target) in enumerate(PAGES):
            lp = LazyPage(name, target, on_created=self._on_page_created)
            self.lazy.append(lp)
            pos = (NavigationItemPosition.BOTTOM if name == "settings"
                   else NavigationItemPosition.SCROLL)
            group = NAV_GROUPS.get(name)
            if group is not None:
                # 折叠时标题高度为 0，只剩分隔线；展开时显示分组名
                if i:
                    self.navigationInterface.addSeparator(pos)
                self.navigationInterface.addItemHeader(group, pos)
            self.addSubInterface(lp, icon, text, pos)
        self.navigationInterface.addItem(
            routeKey="theme_toggle",
            icon=FIF.CONSTRACT,
            text="切换深色 / 浅色",
            onClick=self._toggle_theme,
            selectable=False,
            position=NavigationItemPosition.BOTTOM,
        )
        self.navigationInterface.setExpandWidth(200)
        self._no_tip = _NoTipFilter(self)
        for w in self.navigationInterface.findChildren(QWidget):
            w.setToolTip("")
            w.installEventFilter(self._no_tip)
        self._route_timer = QTimer(self)
        self._route_timer.setSingleShot(True)
        self._route_timer.setInterval(350)
        self._route_timer.timeout.connect(self._save_route)
        self.stackedWidget.currentChanged.connect(self._on_page_changed)

        self._build_titlebar_tools()
        self._jump_shortcut = QShortcut(QKeySequence("Ctrl+K"), self, activated=self._quick_jump)

        self._refresh_shortcut = QShortcut(QKeySequence("F5"), self, activated=self._refresh_page)
        self._settings_shortcut = QShortcut(QKeySequence("Ctrl+,"), self,
                                            activated=lambda: self.goto("settings"))

        # ---- 采集 ----
        self.poller = StatsPoller(interval_ms=self.cfg.refresh_ms)
        self.poller.stats_ready.connect(self._on_stats)
        self.poller.pause_hidden_pages = self.cfg.pause_when_hidden

        # 每分钟回收一次长时间未访问的页面
        self._gc_timer = QTimer(self)
        self._gc_timer.setInterval(60_000)
        self._gc_timer.timeout.connect(self._release_idle_pages)
        self._gc_timer.start()

        # 仅隐藏一段时间后归还工作集，避免阅读/键盘操作时强制换页。
        self._hidden_timer = QTimer(self)
        self._hidden_timer.setSingleShot(True)
        self._hidden_timer.setInterval(self.HIDDEN_RELEASE_SECONDS * 1000)
        self._hidden_timer.setTimerType(Qt.PreciseTimer)
        self._hidden_timer.timeout.connect(self._release_idle_pages)
        self._sync_poll_mode()
        self.poller.start()

        self.tray = None
        self._init_tray()
        self._apply_settings()

        # 主题变化时重绘所有自绘控件
        qconfig.themeChanged.connect(self._repaint_all)
        QApplication.styleHints().colorSchemeChanged.connect(self._system_theme_changed)

        old_routes = ('overview','process','clean','optimize','tools','settings')
        route = self.cfg.last_route or old_routes[min(self.cfg.last_page,5)]
        idx = next((i for i,p in enumerate(PAGES) if p[0]==route),0)
        self.switchTo(self.lazy[idx])
        self.lazy[idx].ensure()
        self._fit_initial_geometry()
        if self.width() >= 1180 and not self.cfg.compact:
            self.navigationInterface.expand(useAni=False)

    # ================================================================ 布局
    def _fit_initial_geometry(self) -> None:
        screen = self.screen()
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        # Qt reports logical pixels here. Keep both the requested size and the
        # minimum inside the work area so Windows accepts the first geometry.
        width = min(1240, max(1, available.width() - 32))
        height = min(820, max(1, available.height() - 32))
        self.setMinimumSize(min(960, width), min(540, height))
        geometry = QRect(0, 0, width, height)
        geometry.moveCenter(available.center())
        self.setGeometry(geometry)

    def _build_titlebar_tools(self) -> None:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 12, 0)
        lay.setSpacing(6)

        self.jump_btn = PushButton(FIF.SEARCH, "搜索    Ctrl+K")
        self.jump_btn.setAccessibleName("搜索页面和工具")
        self.jump_btn.setToolTip("搜索页面和工具 (Ctrl+K)")
        self.jump_btn.clicked.connect(self._quick_jump)
        lay.addWidget(self.jump_btn)
        lay.addSpacing(6)
        self.live = LiveChip()
        lay.addWidget(self.live)

        self.pause_btn = TransparentToolButton(FIF.PAUSE)
        self.pause_btn.setFixedSize(32, 32)
        self.pause_btn.setToolTip("暂停 / 继续采集")
        self.pause_btn.installEventFilter(ToolTipFilter(self.pause_btn, 300,
                                                        ToolTipPosition.BOTTOM))
        self.pause_btn.clicked.connect(self._toggle_pause)
        lay.addWidget(self.pause_btn)

        self.floating_btn = PushButton(FIF.PIN, "性能浮窗")
        self.floating_btn.setToolTip("在桌面显示 CPU、内存和实时网速")
        self.floating_btn.clicked.connect(self.toggle_floating)
        lay.addWidget(self.floating_btn)

        self.quick_btn = PillPushButton(FIF.BROOM, "释放内存")
        self.quick_btn.setCheckable(False)
        self.quick_btn.setToolTip("立即执行一次内存释放（不结束进程）")
        self.quick_btn.installEventFilter(ToolTipFilter(self.quick_btn, 300,
                                                        ToolTipPosition.BOTTOM))
        self.quick_btn.clicked.connect(self._quick_clean)
        lay.addWidget(self.quick_btn)

        # 窗口按钮在 hBoxLayout 末尾的子布局里，插到它前面
        tb = self.titleBar
        tb.hBoxLayout.insertWidget(tb.hBoxLayout.count() - 1, box, 0, Qt.AlignVCenter)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "jump_btn"):
            text = "搜索    Ctrl+K" if self.width() >= 980 else "搜索"
            if self.jump_btn.text() != text:
                self.jump_btn.setText(text)
            self.live.setVisible(self.width() >= 800)

    def _refresh_page(self):
        if self._closing or QApplication.activeModalWidget():
            return
        current = self.stackedWidget.currentWidget()
        page = current.page
        if page is None:
            return
        route = current.objectName()
        if route == "overview":
            if self._paused:
                notify(self, "info", "监控已暂停", "继续监控后即可刷新")
            else:
                self.poller.refresh()
        elif route == "storage":
            if page._scan_job is None:
                if page._view_name == "start":
                    if not page._tasks:
                        page._load_drives()
                else:
                    page.rescan_current()
        elif route == "clean":
            page.scan()
        elif route == "optimize":
            page.refresh_btn.click()
        elif route == "tools":
            panel = page.current_panel
            if page.open_tool_key == "audio":
                panel.load()
            elif page.open_tool_key == "owners":
                panel.query()
            elif page.open_tool_key == "topmost":
                panel.sync()
        elif callable(getattr(page, "refresh", None)):
            page.refresh()

    def _quick_jump(self):
        if self._closing or QApplication.activeModalWidget():
            return
        from ui.workspace import QuickJump
        dialog = QuickJump(self, PAGES)
        dialog.exec()
        key = dialog.choice
        dialog.deleteLater()
        if not key:
            return
        if key == "floating":
            self.toggle_floating()
        elif any(name == key for name, *_ in PAGES):
            self.goto(key)
            if key == "tools":
                self.page("tools").show_catalog()
        else:
            self.goto("tools")
            self.page("tools").open_tool(key)

    def _on_page_created(self, page) -> None:
        if hasattr(page, "on_changed"):           # 设置页
            page.on_changed = self._apply_settings
        if hasattr(page, "set_animated"):
            page.set_animated(self.cfg.animations)
        if hasattr(page, "set_history"):
            page.set_history(self.cfg.history_points)
        if self._last_data is not None and hasattr(page, "update_data"):
            page.update_data(self._last_data)

    def _on_page_changed(self, idx: int) -> None:
        if 0 <= idx < len(PAGES):
            self.cfg.last_page = idx
            self.cfg.last_route = PAGES[idx][0]
            self._route_timer.start()
            if self.cfg.last_route != "settings":
                nav = self.navigationInterface
                nav.panel.scrollArea.ensureWidgetVisible(nav.widget(self.cfg.last_route), 0, 4)
        # 切换页面时立刻收起悬停气泡，避免它在屏幕上闪一下
        from PySide6.QtWidgets import QToolTip
        QToolTip.hideText()

    def _save_route(self) -> None:
        self._route_timer.stop()
        self.cfg.save()

    def page(self, name: str):
        for lp in self.lazy:
            if lp.objectName() == name:
                return lp.page
        return None

    def goto(self, name: str) -> None:
        for lp in self.lazy:
            if lp.objectName() == name:
                self.switchTo(lp)
                lp.ensure()
                return

    def toggle_floating(self):
        if self.floating is None:
            from ui.desktop_tools import FloatingMonitor
            self.floating = FloatingMonitor()
            self.floating.navigate.connect(self._floating_goto)
            self.floating.customize.connect(self.edit_floating_layout)
            if hasattr(self.floating, "clickThroughChanged") and hasattr(self, "act_click_through"):
                self.floating.clickThroughChanged.connect(self.act_click_through.setVisible)
            self.floating.closed.connect(lambda: (self._sync_floating_actions(False),
                                                  self._sync_poll_mode()))
            if self._last_data:
                self.floating.update_data(self._last_data)
            screen = self.screen()
            if screen and not self.cfg.floating_pos:   # 有记忆位置时由浮窗自己恢复
                rect = screen.availableGeometry()
                self.floating.move(rect.right() - self.floating.width() - 18, rect.top() + 18)
        visible = not self.floating.isVisible()
        self.floating.setVisible(visible)
        self._sync_floating_actions(visible)
        self._sync_poll_mode()

    def _cancel_click_through(self):
        if self.floating is not None and hasattr(self.floating, "set_click_through"):
            self.floating.set_click_through(False)

    def _sync_floating_actions(self, visible):
        self.floating_btn.setText("隐藏浮窗" if visible else "性能浮窗")
        tools = self.page("tools")
        if tools is not None:
            tools._update_chips()
        if hasattr(self, "act_floating"):
            self.act_floating.setText("隐藏性能浮窗" if visible else "显示性能浮窗")

    def _floating_goto(self,name):
        self._show_window()
        self.goto(name)

    def _low_battery(self, message):
        if self._closing:
            return
        if self.tray is not None and self.tray.isVisible():
            self.tray.showMessage("蓝牙设备电量低", message, QSystemTrayIcon.Warning, 6000)
        elif self.isVisible():
            notify(self, "warning", "蓝牙设备电量低", message, duration=6000)

    def _sync_capture_key(self):
        if not self.cfg.capture_hotkey or self._closing:
            if self._global_capture_key is not None:
                self._global_capture_key.release()
            self._local_capture_key.setEnabled(not self._closing)
            return
        if self._global_capture_key is None:
            from ui.capture_key import CaptureKey
            self._global_capture_key = CaptureKey()
            self._global_capture_key.activated.connect(self.start_screen_translation)
        registered = self._global_capture_key.register()
        self._local_capture_key.setEnabled(not registered)
        if not registered:
            self.cfg.capture_hotkey = False
            self.cfg.save()
            settings = self.page("settings")
            if settings is not None:
                settings.load_values()
            QTimer.singleShot(0, self._capture_key_unavailable)

    def _capture_key_unavailable(self):
        if self.isVisible():
            notify(self, "warning", "全局快捷键不可用", "Ctrl+Alt+Q 注册失败，仍可在主窗口内使用。")
        elif self.tray is not None:
            self.tray.showMessage("全局快捷键不可用", "Ctrl+Alt+Q 注册失败，仍可在主窗口内使用。")

    def start_screen_translation(self):
        if (self._closing or QApplication.activeModalWidget() is not None
                or any(dialog.isVisible() for dialog in self.findChildren(QDialog))):
            return
        if self._capture is None:
            from ui.screen_capture import ScreenCapture
            self._capture = ScreenCapture(self)
            self._capture.captured.connect(self._translate_capture)
            self._capture.cancelled.connect(self._capture_cancelled)
        if not self._capture.active:
            # 在主窗口内触发时临时让出桌面，其他应用中的全局快捷键保持原窗口状态。
            self._capture.start(hide_window=self.isActiveWindow())

    def _capture_cancelled(self):
        if not self._closing and self._capture.error:
            self._show_window()
            notify(self, "error", "无法截图", self._capture.error)

    def _translate_capture(self, image):
        if self._closing or image.isNull():
            return
        self._show_window()
        self.goto("tools")
        hub = self.page("tools")
        hub.open_tool("translate")
        hub.current_panel.translate_image(image)

    def edit_floating_layout(self):
        from ui.floating_layout import LayoutDialog
        self._show_window()
        dialog = LayoutDialog(self.cfg, self)
        try:
            if dialog.exec():
                self.cfg.floating_layout = dialog.layout_name()
                self.cfg.floating_metrics = dialog.selected()
                self.cfg.save()
                if self.floating is not None:
                    self.floating.apply_layout(self.cfg.floating_layout, self.cfg.floating_metrics)
        finally:
            dialog.deleteLater()

    # ================================================================ 资源回收
    PAGE_IDLE_SECONDS = 90         # 窗口可见时：超过 90 秒未打开的页面被回收
    HIDDEN_RELEASE_SECONDS = 45    # 窗口隐藏到托盘 45 秒后：回收概览以外的全部页面

    def _release_idle_pages(self) -> None:
        now = time.monotonic()
        hidden_long = (self._hidden_since is not None
                       and now - self._hidden_since >= self.HIDDEN_RELEASE_SECONDS)
        released = 0
        tools = self.page("tools")
        if tools is not None:
            released += tools.release_idle_tools(now, self.HIDDEN_RELEASE_SECONDS if hidden_long else self.PAGE_IDLE_SECONDS)
        for lp in self.lazy:
            if lp.page is None or lp.objectName() == "overview":
                continue
            if lp is self.stackedWidget.currentWidget() and not hidden_long:
                continue
            idle = now - getattr(lp, "last_seen", now)
            if hidden_long or idle >= self.PAGE_IDLE_SECONDS:
                released += lp.release()
        if hidden_long and (released or self.sender() is self._hidden_timer):
            QTimer.singleShot(0, self._trim_memory)

    def _trim_memory(self) -> None:
        """回收 Python 垃圾并把本进程的空闲工作集交还系统。"""
        if self._hidden_since is None:
            return
        import gc
        gc.collect()
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                k32 = ctypes.WinDLL("kernel32")
                k32.GetCurrentProcess.restype = wintypes.HANDLE
                k32.SetProcessWorkingSetSize.argtypes = [
                    wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
                minus_one = ctypes.c_size_t(-1).value
                k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), minus_one, minus_one)
            except Exception:
                pass

    def _sync_poll_mode(self) -> None:
        """窗口和浮窗都不可见时，采集线程切到低频后台模式。"""
        if getattr(self, "poller", None) is None:
            return
        floating = self.floating is not None and self.floating.isVisible()
        background = not self.isVisible() and not floating
        self.poller.set_background(background)
        if background:
            if self._hidden_since is None:
                self._hidden_since = time.monotonic()
                # 隐藏后稍等片刻再回收，避免来回切换时反复重建
                self._hidden_timer.start()
        else:
            self._hidden_timer.stop()
            self._hidden_since = None

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_poll_mode()
        # 只有隐藏期间跳过的快照才需要补上，避免重复记录最后一个数据点。
        overview = self.lazy[0].page
        if overview is not None and self._last_data is not None and self.cfg.pause_when_hidden:
            if overview.latest_sample is not self._last_data:
                overview.update_data(self._last_data)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync_poll_mode()

    def _repaint_all(self, *_):
        for w in self.findChildren(QWidget):
            w.update()

    # ================================================================ 数据
    def _on_stats(self, data: dict) -> None:
        if self._paused or self._closing:
            return
        lightweight = data.get("lightweight", False)
        if not lightweight:
            self._last_data = data
            if self.floating is not None and self.floating.isVisible():
                self.floating.update_data(data)

        if self.tray is not None:
            drive = os.environ.get("SystemDrive", "C:").upper()
            disk = next((d.percent for d in data.get("disks", ()) if d.mount.upper().startswith(drive)), None)
            disk_text = "—" if disk is None else f"{disk:.0f}%"
            self.tray.setToolTip(
                f"Nebula Monitor\nCPU {data['cpu'].percent:.0f}%　"
                f"内存 {data['mem'].percent:.0f}%　系统盘 {disk_text}"
            )

        self._check_alerts(data)
        self._maybe_auto_clean(data["mem"].percent)

        if lightweight or (not self.isVisible() and self.cfg.pause_when_hidden):
            return
        # 概览需要连续曲线：一旦创建就始终喂数据；其它页只在可见时更新
        current = self.stackedWidget.currentWidget()
        for lp in self.lazy:
            if lp.page is None or not hasattr(lp.page, "update_data"):
                continue
            if lp.objectName() == "overview" or lp is current:
                lp.page.update_data(data)

    def _check_alerts(self, data: dict) -> None:
        if not self.cfg.alert_enabled or self.tray is None:
            self._alert_since.clear()
            return
        now = time.monotonic()
        checks = [
            ("cpu", "CPU", data["cpu"].percent, self.cfg.alert_cpu),
            ("mem", "内存", data["mem"].percent, self.cfg.alert_mem),
        ]
        sysdisk = next((d for d in data.get("disks", [])
                        if d.mount.upper().startswith(os.environ.get("SYSTEMDRIVE", "C:").upper())),
                       None)
        if sysdisk is not None:
            checks.append(("disk", f"系统盘 {sysdisk.mount}", sysdisk.percent,
                           self.cfg.alert_disk))
        for key, label, value, limit in checks:
            if value < limit:
                self._alert_since.pop(key,None)
                continue
            since = self._alert_since.setdefault(key,now)
            if now-since >= self.cfg.alert_duration and now - self._alert_last.get(key, -1e9) >= self.cfg.alert_cooldown:
                self._alert_last[key] = now
                self.tray.showMessage(
                    "Nebula Monitor · 资源告警",
                    f"{label} 占用 {value:.0f}%，已超过阈值 {limit}%。",
                    QSystemTrayIcon.Warning, 4000,
                )

    def _maybe_auto_clean(self, mem_percent: float) -> None:
        if not self.cfg.auto_clean_memory:
            return
        if mem_percent < self.cfg.auto_clean_threshold:
            return
        if time.monotonic() - self._last_auto_clean < 120:
            return
        self._last_auto_clean = time.monotonic()
        self._run_memory_clean(auto=True, percent=mem_percent)

    # ================================================================ 操作
    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        self._alert_since.clear()
        self.poller.set_paused(self._paused)
        self.pause_btn.setIcon(FIF.PLAY if self._paused else FIF.PAUSE)
        self.live.set_state(not self._paused, self.cfg.refresh_ms)
        if self.tray is not None:
            self.act_pause.setText("继续监控" if self._paused else "暂停监控")

    def _system_theme_changed(self, _scheme) -> None:
        if self.cfg.theme_mode == "auto":
            apply_theme_mode("auto")

    def _toggle_theme(self) -> None:
        self.cfg.theme_mode = "light" if isDarkTheme() else "dark"
        self.cfg.save()
        apply_theme_mode(self.cfg.theme_mode)
        settings = self.page("settings")
        if settings is not None and hasattr(settings, "load_values"):
            settings.load_values()

    def _quick_clean(self) -> None:
        self._run_memory_clean(auto=False)

    def _run_memory_clean(self, auto: bool, percent: float = 0.0) -> None:
        if any(w.isRunning() for w in self._workers):
            return
        self.quick_btn.setEnabled(False)
        self.quick_btn.setText("释放中…")
        w = TaskWorker(memory_cleaner.clean_memory, self.cfg)
        w.done.connect(lambda r: self._on_clean_done(r, auto, percent))
        w.failed.connect(lambda msg: self._on_clean_done(None, auto, percent, msg))
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        self._workers.append(w)
        w.start()

    def _on_clean_done(self, result, auto: bool, percent: float, err: str = "") -> None:
        self.quick_btn.setEnabled(True)
        self.quick_btn.setText("释放内存")
        if result is None:
            text = f"清理失败：{err}"
            kind = "error"
        else:
            text = f"已释放 {fmt_bytes(result['freed_bytes'])}"
            if not result.get("is_admin"):
                text += "（非管理员，仅裁剪工作集）"
            kind = "success"
        if auto:
            if self.cfg.auto_clean_notify and self.tray is not None:
                self.tray.showMessage(
                    "Nebula Monitor",
                    f"内存占用达 {percent:.0f}%，已自动清理：{text}",
                    QSystemTrayIcon.Information, 2500,
                )
            return
        if self.isVisible():
            notify(self, kind, "内存释放", text)
        elif self.tray is not None and self.cfg.show_tray_notification:
            self.tray.showMessage("Nebula Monitor", text,
                                  QSystemTrayIcon.Information, 2000)
        clean = self.page("clean")
        if clean is not None and hasattr(clean, "on_external_clean") and result:
            clean.on_external_clean(result)

    # ================================================================ 设置
    def _apply_settings(self) -> None:
        self.cfg = get_settings()
        accent = QColor(self.cfg.accent)
        if accent != QColor(theme.accent()):
            setThemeColor(accent, save=False, lazy=True)
            self._repaint_all()
        apply_theme_mode(self.cfg.theme_mode)
        self.stackedWidget.setAnimationEnabled(self.cfg.animations)
        try:
            self.setMicaEffectEnabled(self.cfg.mica_effect)
        except Exception:
            pass
        self.setWindowOpacity(self.cfg.window_opacity / 100.0)
        self.poller.pause_hidden_pages = self.cfg.pause_when_hidden
        self.poller.set_interval(self.cfg.refresh_ms)
        self.live.set_state(not self._paused, self.cfg.refresh_ms)
        self._sync_capture_key()
        self.bluetooth.configure(self.cfg.bluetooth_alerts, self.cfg.bluetooth_threshold)
        if self.floating is not None:
            self.floating.apply_layout(self.cfg.floating_layout, self.cfg.floating_metrics)
        for lp in self.lazy:
            if lp.page is None:
                continue
            lp.page.apply_page_layout()
            if hasattr(lp.page, "set_animated"):
                lp.page.set_animated(self.cfg.animations)
            if hasattr(lp.page, "set_history"):
                lp.page.set_history(self.cfg.history_points)
        if self.tray is not None:
            self.tray.setVisible(self.cfg.tray_show)

    # ================================================================ 托盘
    def _init_tray(self) -> None:
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            self.tray = QSystemTrayIcon(self)
            self.tray.setIcon(QIcon(resource_path(os.path.join("assets", "app.ico"))))
            self.tray.setToolTip("Nebula Monitor")

            menu = RoundMenu(parent=self)
            menu.addAction(Action(FIF.HOME, "显示主窗口", triggered=self._show_window))
            menu.addAction(Action(FIF.CLIPPING_TOOL, "截图翻译",
                                  triggered=lambda: QTimer.singleShot(150, self.start_screen_translation)))
            menu.addAction(Action(FIF.BROOM, "立即释放内存", triggered=self._quick_clean))
            self.act_floating = Action(FIF.PIN, "显示性能浮窗", triggered=self.toggle_floating)
            menu.addAction(self.act_floating)
            self.act_click_through = Action(FIF.CANCEL, "取消浮窗鼠标穿透",
                                            triggered=self._cancel_click_through)
            self.act_click_through.setVisible(False)
            menu.addAction(self.act_click_through)
            self.act_pause = Action(FIF.PAUSE, "暂停监控", triggered=self._toggle_pause)
            menu.addAction(self.act_pause)
            menu.addSeparator()
            menu.addAction(Action(FIF.CLOSE, "退出", triggered=self._quit))
            self._tray_menu = menu
            self.tray.activated.connect(self._tray_activated)
            self.tray.setVisible(self.cfg.tray_show)
        except Exception:
            self.tray = None

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Context:
            from PySide6.QtGui import QCursor
            self._tray_menu.exec(QCursor.pos())
        elif reason == QSystemTrayIcon.DoubleClick:
            self._show_window()
        elif reason == QSystemTrayIcon.Trigger:
            if self.cfg.tray_click_toggle and self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        if self._closing:
            return
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            if self.cfg.minimize_to_tray and self.tray is not None and self.tray.isVisible():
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
        if (not self._quitting and self.cfg.close_to_tray
                and self.tray is not None and self.tray.isVisible()):
            event.ignore()
            self._hide_with_notice()
        else:
            event.accept()
            self._quit()

    def _quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._sync_capture_key()
        if self._capture is not None and self._capture.active:
            self._capture.cancel()
        self.bluetooth.shutdown()
        if getattr(self, "clipboard_history", None) is not None:
            self.clipboard_history.enable(False)
            self.clipboard_history.clear()
        self._gc_timer.stop()
        self.poller.stop()
        self.hide()
        self._hidden_timer.stop()
        if self._route_timer.isActive():
            self._save_route()
        for lp in self.lazy:
            if lp.page is not None and hasattr(lp.page, "shutdown"):
                lp.page.shutdown()
        if self.floating is not None:
            self.floating.close()
        if self.tray is not None:
            self.tray.hide()
        self._finish_quit()

    def _finish_quit(self) -> None:
        # 取消请求只发一次，等待期间继续处理完成信号，避免销毁运行中的 QThread。
        if self.poller.isRunning() or running_workers(self):
            QTimer.singleShot(150, self._finish_quit)
            return
        self._quitting = True
        QApplication.quit()
