"""实用工具：启动器磁贴网格（搜索 / 最近使用 / 分组）+ 按需创建的工具详细视图。

- 列表：每个工具一块磁贴（彩色图标徽章、标题、一行说明、可选状态胶囊），整块可点击，
  支持键盘（Tab 聚焦、Enter / Space 打开）。
- 详情：统一页头（返回工具列表、图标、标题、说明、状态胶囊）+ 工具自身的双栏布局。
  详细视图在第一次打开时才创建；Esc 返回列表。
- 保持唤醒、计时提醒、窗口置顶快捷键属于页面级服务，离开详情后继续生效；
  有它们在运行时 ``can_release()`` 返回 False，避免页面被回收。
"""
from __future__ import annotations

import ctypes
from importlib import import_module

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QColor
from PySide6.QtWidgets import QWidget, QVBoxLayout, QGridLayout, QHBoxLayout
from qfluentwidgets import SearchLineEdit, StrongBodyLabel, FluentIcon as FIF

from ui.feature_base import FeaturePage
from ui.common import notify
from ui.tools.base import ToolTile, ToolHeader, StatePanel, caption
from ui.tools.services import AwakeService, ReminderService, fmt_left_short

# (key, 分组, 标题, 图标, 说明, 搜索关键词, 视图 "模块:类" 或 None 表示直接执行的动作)
TOOLS = (
    ("translate", "文字与图片", "翻译", FIF.LANGUAGE, "Ctrl+Alt+Q 截图翻译，也可输入文字或粘贴图片",
     "翻译 文字 图片 截图 识别 剪贴板 translate translation OCR", "ui.tools.translate_view:TranslateView"),
    ("ocr", "文字与图片", "文字提取", FIF.CLIPPING_TOOL, "在本机识别截图或图片中的文字，支持复制",
     "识图 截屏 文字提取 识别 OCR", "ui.tools.ocr_view:OcrView"),
    ("clipboard", "文字与图片", "剪贴板管理", FIF.PASTE, "记录、搜索和收藏本次运行中复制的文字与图片",
     "粘贴 剪贴板 剪切板 历史 收藏 clipboard", "ui.tools.clipboard_view:ClipboardView"),
    ("convert", "文字与图片", "图片转换", FIF.IMAGE_EXPORT, "批量转换 PNG / JPG / WEBP 等格式，调整质量与尺寸",
     "格式 压缩 webp jpg png convert", "ui.tools_page:ImageConversionPanel"),
    ("image", "文字与图片", "图片处理", FIF.PHOTO, "裁剪、旋转、添加文字水印，实时预览并去除 EXIF",
     "裁剪 旋转 水印 exif crop", "ui.tools.file_views:ImageView"),
    ("hash", "文件管理", "文件校验", FIF.FINGERPRINT, "计算 SHA-256 / MD5 等校验值并与预期值比对",
     "哈希 hash sha md5 校验 完整性", "ui.tools.file_views:HashView"),
    ("rename", "文件管理", "批量重命名", FIF.EDIT, "查找替换、前后缀与序号，预览确认后再执行",
     "改名 rename 序号 前缀", "ui.tools.file_views:RenameView"),
    ("listing", "文件管理", "目录清单", FIF.DOCUMENT, "生成文件夹目录树，复制或导出为文本",
     "目录 树 tree 导出 列表", "ui.tools.file_views:ListingView"),
    ("owners", "文件管理", "文件占用", FIF.SEARCH, "查找正在使用某个文件的程序",
     "占用 锁定 解锁 删除不了 lock", "ui.tools.file_views:OwnersView"),
    ("floating", "桌面与系统", "性能浮窗", FIF.SPEED_HIGH, "显示或隐藏浮窗，右键可自定义指标和排列顺序",
     "悬浮窗 浮窗 置顶 监控", None),
    ("color", "桌面与系统", "屏幕取色", FIF.PALETTE, "拾取屏幕任意颜色，复制 HEX / RGB / HSL",
     "颜色 取色 hex rgb 吸管", "ui.tools.desktop_views:ColorView"),
    ("awake", "桌面与系统", "保持唤醒", FIF.POWER_BUTTON, "在指定时长内阻止电脑睡眠",
     "唤醒 休眠 睡眠 不息屏 caffeine", "ui.tools.desktop_views:AwakeView"),
    ("topmost", "桌面与系统", "窗口置顶", FIF.PIN, "用 Ctrl+Alt+T 让任意窗口保持在最前",
     "置顶 前台 快捷键 pin", "ui.tools.desktop_views:TopmostView"),
    ("audio", "桌面与系统", "音频输出", FIF.SPEAKERS, "切换 Windows 默认播放设备",
     "声音 扬声器 耳机 音频 设备", "ui.tools.desktop_views:AudioView"),
    ("reminder", "桌面与系统", "计时提醒", FIF.STOP_WATCH, "倒计时、番茄钟与重复休息提醒",
     "倒计时 计时 番茄 提醒 闹钟", "ui.tools.desktop_views:ReminderView"),
)
GROUP_ORDER = ("文字与图片", "文件管理", "桌面与系统")
MAX_RECENT = 4
TILE_MIN = 280


class _Section(QWidget):
    """分组标题 + 自适应列数的磁贴网格。"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = StrongBodyLabel(title)
        head.addWidget(self.title)
        self.count = caption("", wrap=False)
        head.addWidget(self.count)
        head.addStretch(1)
        lay.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        lay.addLayout(self.grid)
        self.tiles: list[ToolTile] = []
        self.cols = 0

    def set_tiles(self, tiles: list[ToolTile]) -> None:
        for t in self.tiles:
            self.grid.removeWidget(t)
            if t not in tiles:
                t.hide()
        self.tiles = list(tiles)
        self.cols = 0

    def reflow(self, cols: int) -> None:
        visible = [t for t in self.tiles if t.property("match") is not False]
        for t in self.tiles:
            self.grid.removeWidget(t)
        for i, t in enumerate(visible):
            self.grid.addWidget(t, i // cols, i % cols)
            t.show()
        for t in self.tiles:
            if t not in visible:
                t.hide()
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        self.cols = cols
        self.count.setText(f"{len(visible)} 个工具" if visible else "")
        self.setVisible(bool(visible))


class UtilitiesPage(FeaturePage):
    topmost_changed = Signal()

    def __init__(self, parent=None):
        super().__init__("utilities", "实用工具", "翻译、文件、图片、桌面与系统小工具", parent)
        self.status.hide()
        self.meta = {t[0]: t for t in TOOLS}
        # 有详细视图的工具（动作类磁贴如「性能浮窗」不在其中）
        self.tools = {t[0]: (t[0], t[2], t[3], t[4], t[6]) for t in TOOLS if t[6]}
        self.panels: dict = {}
        self.current_panel = None
        self.open_tool_key = None
        self.catalog_scroll = 0
        self.recent: list[str] = self._load_recent()
        self.hotkey = None
        self.clipboard_history = getattr(self.window(), "clipboard_history", None)
        self._left_page = False

        # 页面级服务
        self.awake = AwakeService(self)
        self.reminder = ReminderService(self)
        self.awake.changed.connect(self._update_chips)
        self.reminder.changed.connect(self._update_chips)
        self.reminder.fired.connect(self._reminder_fired)

        # 标题栏右侧：搜索
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("搜索工具")
        self.search.setFixedWidth(260)
        self.search.textChanged.connect(self._filter)
        self.actions.insertWidget(0, self.search)

        # 详情页头
        self.header = ToolHeader(self.view)
        self.header.hide()
        self.back_btn = self.header.back_btn
        self.back_btn.clicked.connect(self.show_catalog)
        self.vbox.addWidget(self.header)

        self.catalog = self._build_catalog()
        QShortcut(QKeySequence(Qt.Key_Escape), self, self._on_escape,
                  context=Qt.WidgetWithChildrenShortcut)
        self.show_catalog()
        self._update_chips()

    # ------------------------------------------------------------ 列表
    def _make_tile(self, key: str) -> ToolTile:
        _k, _g, title, icon, desc, _kw, _v = self.meta[key]
        tile = ToolTile(key, title, icon, desc, lambda k=key: self.open_tool(k))
        self.tiles_by_key.setdefault(key, []).append(tile)
        return tile

    def _build_catalog(self) -> QWidget:
        catalog = QWidget(self.view)
        lay = QVBoxLayout(catalog)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(22)
        self.tiles_by_key: dict[str, list[ToolTile]] = {}
        self.recent_section = _Section("最近使用")
        lay.addWidget(self.recent_section)
        self.recent_tiles = {}
        self.sections = []
        for group in GROUP_ORDER:
            sec = _Section(group)
            sec.set_tiles([self._make_tile(t[0]) for t in TOOLS if t[1] == group])
            for t in sec.tiles:
                t.setProperty("match", True)
            self.sections.append(sec)
            lay.addWidget(sec)
        self.no_match = StatePanel(min_height=240)
        self.no_match.show_state(FIF.SEARCH, "没有找到匹配的工具", "换个关键词试试，例如「图片」「校验」「唤醒」",
                                 "清除搜索", lambda: self.search.clear())
        self.no_match.hide()
        lay.addWidget(self.no_match)
        lay.addStretch(1)
        self._sync_recent()
        return catalog

    def _columns(self) -> int:
        w = self.viewport().width() - 64
        return max(1, min(4, (w + 12) // (TILE_MIN + 12)))

    def _reflow(self) -> None:
        cols = self._columns()
        for sec in (self.recent_section, *self.sections):
            sec.reflow(cols)
        if self.search.text().strip():
            self.recent_section.hide()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.current_panel is self.catalog and self._columns() != self.sections[0].cols:
            self._reflow()

    def _sync_recent(self) -> None:
        tiles = []
        for key in self.recent[:MAX_RECENT]:
            tile = self.recent_tiles.get(key)
            if tile is None:
                tile = self.recent_tiles[key] = self._make_tile(key)
            tile.setProperty("match", True)
            tiles.append(tile)
        for key, tile in self.recent_tiles.items():
            if tile not in tiles:
                tile.setProperty("match", False)
        self.recent_section.set_tiles(tiles + [t for t in self.recent_tiles.values() if t not in tiles])
        self._update_chips()

    def _filter(self, text: str) -> None:
        words = text.strip().lower().split()
        any_match = False
        for sec in self.sections:
            for tile in sec.tiles:
                _k, group, title, _i, desc, kw, _v = self.meta[tile.key]
                hay = f"{title} {desc} {kw} {tile.key}".lower()
                ok = all(w in hay for w in words)
                tile.setProperty("match", ok)
                any_match |= ok
        self._reflow()
        self.recent_section.setVisible(not words and bool(self.recent))
        self.no_match.setVisible(not any_match)

    def _load_recent(self) -> list[str]:
        try:
            from core.config import get_settings, Settings
            if "recent_tools" in Settings.__dataclass_fields__:  # type: ignore[attr-defined]
                return [k for k in get_settings().recent_tools if k in dict.fromkeys(t[0] for t in TOOLS)]
        except Exception:  # noqa: BLE001
            pass
        return []

    def _remember(self, key: str) -> None:
        self.recent = [key, *[k for k in self.recent if k != key]][:MAX_RECENT]
        try:
            from core.config import get_settings, Settings
            if "recent_tools" in Settings.__dataclass_fields__:  # type: ignore[attr-defined]
                cfg = get_settings()
                cfg.recent_tools = list(self.recent)
                cfg.save()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ 状态胶囊
    def _chip(self, key: str) -> tuple[str, str]:
        if key == "awake" and self.awake.active:
            if not self.awake.total:
                return "运行中 · 不限时", "amber"
            return f"运行中 · {fmt_left_short(self.awake.remaining())}", "amber"
        if key == "reminder" and self.reminder.active:
            if self.reminder.paused:
                return "已暂停", "gray"
            return f"进行中 · {fmt_left_short(self.reminder.remaining())}", "blue"
        if key == "topmost" and self.hotkey is not None and self.hotkey.enabled:
            n = len(self.hotkey.targets)
            return ("Ctrl+Alt+T 已启用" + (f" · {n} 个窗口" if n else "")), "green"
        if key == "floating":
            fl = getattr(self.window(), "floating", None)
            if fl is not None and fl.isVisible():
                return "显示中", "green"
        if key == "clipboard" and getattr(self, "clipboard_history", None) is not None:
            if self.clipboard_history.enabled:
                return "记录中", "blue"
        return "", "gray"

    def _update_chips(self, *_):
        for key, tiles in getattr(self, "tiles_by_key", {}).items():
            text, kind = self._chip(key)
            for t in tiles:
                t.set_chip(text, kind)
        if self.open_tool_key:
            self.header.set_chip(*self._chip(self.open_tool_key))

    # ------------------------------------------------------------ 导航
    def open_tool(self, key):
        if key == "floating":
            win = self.window()
            if hasattr(win, "toggle_floating"):
                win.toggle_floating()
            self._remember(key)
            QTimer.singleShot(0, self._update_chips)
            return
        if key not in self.tools or key == self.open_tool_key:
            return
        if self.current_panel is self.catalog:
            self.catalog_scroll = self.verticalScrollBar().value()
        else:
            self._leave_current()
        _, title, icon, description, target = self.tools[key]
        panel = self.panels.get(key)
        if panel is None:
            module, cls = target.split(":")
            klass = getattr(import_module(module), cls)
            panel = klass(self.view) if key == "convert" else klass(self, self.view)
            self.panels[key] = panel
            if key == "rename":
                self.rename_table = panel.table   # 兼容旧接口
        self.open_tool_key = key
        self.header.set_tool(key, title, icon, description)
        self._set_catalog_chrome(False)
        self._show_panel(panel)
        self._remember(key)
        self._update_chips()
        self.back_btn.setFocus()
        if hasattr(panel, "on_enter"):
            panel.on_enter()

    def show_catalog(self):
        self._leave_current()
        self.open_tool_key = None
        self._set_catalog_chrome(True)
        if self.current_panel is not self.catalog:
            self._sync_recent()
            self._show_panel(self.catalog)
            self._filter(self.search.text())
            QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(self.catalog_scroll)
                              if self.current_panel is self.catalog else None)
        self._update_chips()

    def _leave_current(self) -> None:
        panel = self.current_panel
        if panel is not None and panel is not self.catalog and hasattr(panel, "on_leave"):
            panel.on_leave()

    def _set_catalog_chrome(self, catalog: bool) -> None:
        self.title_label.setVisible(catalog)
        self.subtitle_label.setVisible(catalog)
        for i in range(self.actions.count()):
            w = self.actions.itemAt(i).widget()
            if w is not None:
                w.setVisible(catalog)
        self.header.setVisible(not catalog)

    def _show_panel(self, panel):
        if self.current_panel is not None:
            self.vbox.removeWidget(self.current_panel)
            self.current_panel.hide()
        self.current_panel = panel
        self.vbox.addWidget(panel)
        panel.show()
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)

    def _on_escape(self) -> None:
        if self.current_panel is not self.catalog:
            self.show_catalog()
        elif self.search.text():
            self.search.clear()

    def showEvent(self, event):
        super().showEvent(event)
        if self._left_page or self.current_panel is None:
            self._left_page = False
            self.show_catalog()
        else:
            self._update_chips()

    def hideEvent(self, event):
        super().hideEvent(event)
        win = self.window()
        # 只有在窗口内切换到其他页面时才回到列表；窗口最小化 / 隐藏到托盘（含取色时）保持当前工具
        if win is not None and win.isVisible() and not win.isMinimized():
            self._left_page = True
            self._leave_current()

    # ------------------------------------------------------------ 服务
    def _reminder_fired(self, text: str) -> None:
        host = self.window()
        tray = getattr(host, "tray", None)
        if tray is not None:
            tray.showMessage("Nebula Monitor · 提醒", text)
        notify(self, "info", "计时提醒", text, duration=10000)

    def set_topmost_enabled(self, on: bool) -> None:
        if self.hotkey is None:
            if not on:
                return
            from ui.desktop_tools import TopmostHotkey
            self.hotkey = TopmostHotkey()
            self.hotkey.changed.connect(self._hotkey_changed)
        if not on:
            # 关闭快捷键时一并取消本程序置顶的窗口，避免遗留
            for hwnd in list(self.hotkey.targets):
                self.unpin_window(hwnd)
        self.hotkey.enable(on)
        self._update_chips()
        self.topmost_changed.emit()

    def _hotkey_changed(self, text: str) -> None:
        notify(self, "info", text, "", duration=1400)
        self._update_chips()
        self.topmost_changed.emit()

    def unpin_window(self, hwnd: int) -> None:
        if self.hotkey is None:
            return
        user = ctypes.windll.user32
        if user.IsWindow(ctypes.c_void_p(hwnd)):
            user.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-2), 0, 0, 0, 0, 0x13)
        self.hotkey.targets.discard(hwnd)
        self._update_chips()

    # ------------------------------------------------------------ 生命周期
    def _views(self):
        return [p for p in self.panels.values()]

    def can_release(self) -> bool:
        """有状态的工具在运行（唤醒、计时、快捷键、取色、后台任务）时不允许回收本页。"""
        if self.awake.active or self.reminder.active:
            return False
        if self.hotkey is not None and self.hotkey.enabled:
            return False
        for view in self._views():
            if hasattr(view, "can_release") and not view.can_release():
                return False
            if getattr(view, "picking", False):
                return False
            if any(w.isRunning() for w in getattr(view, "_tasks", []) + getattr(view, "_workers", [])):
                return False
            job = getattr(view, "_job", None)
            if job is not None and job.isRunning():
                return False
        return True

    def shutdown(self):
        self.awake.stop()
        self.reminder.stop()
        if self.hotkey is not None:
            self.hotkey.shutdown()
        for view in self._views():
            if hasattr(view, "shutdown"):
                view.shutdown()
            cancel = getattr(view, "_cancel", None)
            if hasattr(cancel, "set"):
                cancel.set()
