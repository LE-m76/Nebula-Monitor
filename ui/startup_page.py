"""启动项：注册表 Run 键里的开机启动程序，一行一项，开关即可禁用 / 恢复。

- 顶部概览：已启用 / 已由本工具禁用 / 需要管理员权限的数量 + 刷新。
- 列表：程序图标、名称、启动命令（中间省略）、范围胶囊、开关；右键可打开文件位置或复制命令。
- 搜索框 + 全部 / 已启用 / 已禁用 筛选；无结果时显示空状态。

禁用只是把值移到 ``Run\\NebulaDisabled`` 子键（core.windows_tools.toggle_startup），可随时恢复。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

from PySide6.QtCore import Qt, QFileInfo, QPoint, QRectF, QSize, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileIconProvider, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    Action, CaptionLabel, FluentIcon as FIF, IndicatorPosition, PushButton, RoundMenu,
    SearchLineEdit, SegmentedWidget, SubtitleLabel, SwitchButton, TransparentToolButton, isDarkTheme, qconfig,
)

from core.windows_tools import startup_entries, toggle_startup
from ui.common import Card, StatusPill, notify
from ui.empty_state import EmptyState
from ui.feature_base import FeaturePage
from ui.widgets import ElidedCaptionLabel, ElidedStrongLabel, resolve_color

MACHINE = "所有用户"
_EXTS = r"exe|com|bat|cmd|lnk|dll|vbs|ps1|scr"


# ---------------------------------------------------------------- 命令解析
def command_target(command: str) -> str:
    """从启动命令里取出被启动的程序路径（不保证存在）。"""
    s = os.path.expandvars((command or "").strip())
    if not s:
        return ""
    if s.startswith('"'):
        end = s.find('"', 1)
        return s[1:end] if end > 0 else s[1:]
    m = re.match(rf"(.+?\.(?:{_EXTS}))(?=\s|,|$)", s, re.I)
    return m.group(1) if m else s.split(" ", 1)[0]


def resolve_target(command: str) -> tuple[str, bool]:
    """(路径, 是否存在)。没有目录的程序名（如 rundll32.exe）按 PATH 查找。"""
    path = command_target(command)
    if path and not os.path.dirname(path):
        found = shutil.which(path)
        if found:
            path = found
    try:
        exists = bool(path) and os.path.isfile(path)
    except (OSError, ValueError):
        exists = False
    return path, exists


def load_entries() -> list[dict]:
    """后台线程：读取启动项并补充目标路径（磁盘访问不放在界面线程）。"""
    rows = startup_entries()
    for row in rows:
        row["target"], row["exists"] = resolve_target(row.get("command", ""))
    rows.sort(key=lambda r: (r.get("disabled", False), str(r.get("name", "")).casefold()))
    return rows


def _is_admin() -> bool:
    try:
        from core.memory_cleaner import is_admin
        return bool(is_admin())
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 图标
_ICON_CACHE: dict[str, QPixmap | None] = {}
_PROVIDER: QFileIconProvider | None = None


def program_pixmap(path: str, exists: bool, size: int = 32) -> QPixmap | None:
    """程序自身的图标（缓存）；取不到时返回 None，由调用方画通用图标。"""
    key = f"{os.path.normcase(path)}|{size}" if exists else ""
    if not key:
        return None
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    global _PROVIDER
    pix = None
    try:
        if _PROVIDER is None:
            _PROVIDER = QFileIconProvider()
        icon = _PROVIDER.icon(QFileInfo(path))
        if not icon.isNull():
            pm = icon.pixmap(QSize(size, size))
            pix = pm if not pm.isNull() else None
    except Exception:  # noqa: BLE001
        pix = None
    if len(_ICON_CACHE) > 256:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = pix
    return pix


class ProgramIcon(QWidget):
    """32px 程序图标；没有真实图标时画浅色圆角底 + 线性应用图标。"""

    def __init__(self, size: int = 36, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._pix: QPixmap | None = None
        self._dim = False
        qconfig.themeChanged.connect(self.update)

    def set_program(self, path: str, exists: bool, dim: bool) -> None:
        self._pix = program_pixmap(path, exists, 32)
        self._dim = dim
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self._dim:
            p.setOpacity(0.45)
        r = QRectF(self.rect())
        if self._pix is not None:
            s = 28.0
            p.drawPixmap(QRectF((r.width() - s) / 2, (r.height() - s) / 2, s, s).toRect(), self._pix)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(resolve_color("PRIMARY", 46 if isDarkTheme() else 26))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 9, 9)
            FIF.APPLICATION.render(p, r.adjusted(9, 9, -9, -9), fill=resolve_color("PRIMARY").name())
        p.end()


# ---------------------------------------------------------------- 行
class StartupRow(QWidget):
    """一行启动项。``toggled(row, enable)`` 由页面处理。"""

    HEIGHT = 62

    def __init__(self, page: "StartupPage", row: dict, parent=None):
        super().__init__(parent)
        self.page = page
        self.row = row
        self._hover = False
        self.first = False
        self.setFixedHeight(self.HEIGHT)
        self.setAttribute(Qt.WA_Hover)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 16, 0)
        lay.setSpacing(14)
        self.icon = ProgramIcon(36)
        lay.addWidget(self.icon)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        col.addStretch(1)
        self.name = ElidedStrongLabel("")
        self.name.setTextFormat(Qt.PlainText)
        col.addWidget(self.name)
        self.command = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.command.setTextFormat(Qt.PlainText)
        self.command.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        col.addWidget(self.command)
        col.addStretch(1)
        lay.addLayout(col, 1)
        self.missing = StatusPill("文件不存在", "amber")
        lay.addWidget(self.missing)
        self.scope = StatusPill("", "gray")
        lay.addWidget(self.scope)
        self.copy_btn = TransparentToolButton(FIF.COPY)
        self.copy_btn.setFixedSize(30, 30)
        self.copy_btn.setToolTip("复制启动命令")
        self.copy_btn.clicked.connect(lambda: self.page.copy_command(self.row))
        lay.addWidget(self.copy_btn)
        self.switch = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
        self.switch.setOnText("已启用")
        self.switch.setOffText("已禁用")
        self.switch.setFixedWidth(104)
        self.switch.checkedChanged.connect(self._switched)
        lay.addWidget(self.switch)
        qconfig.themeChanged.connect(self.update)
        self.set_row(row)

    def set_row(self, row: dict) -> None:
        self.row = row
        enabled = not row.get("disabled")
        self.icon.set_program(row.get("target", ""), row.get("exists", False), not enabled)
        self.name.setText(str(row.get("name") or "（未命名）"))
        cmd = str(row.get("command") or "")
        self.command.setText(cmd)
        self.command.setToolTip(cmd)
        self.copy_btn.setAccessibleName(f"复制 {row.get('name', '')} 启动命令")
        self.copy_btn.setEnabled(bool(cmd))
        self.switch.setAccessibleName(f"{row.get('name', '')} 开机启动")
        self.missing.setVisible(bool(row.get("target")) and not row.get("exists", True))
        machine = row.get("scope") == MACHINE
        self.scope.set_state(row.get("scope", ""), "blue" if machine else "gray")
        self.scope.setToolTip("写入 HKEY_LOCAL_MACHINE，更改需要管理员权限" if machine
                              else "写入 HKEY_CURRENT_USER，只影响当前用户")
        self.set_busy(self.page.busy())
        self._set_switch(enabled)
        self.switch.setToolTip("需要管理员权限才能修改此项" if machine and not self.page._admin else
                               "关闭后开机不再自动启动，可随时重新打开" if enabled
                               else "已由 Nebula Monitor 禁用，打开即可恢复")

    def set_busy(self, busy: bool) -> None:
        self.switch.setEnabled(not busy and (self.row.get("scope") != MACHINE or self.page._admin))

    def _set_switch(self, checked: bool) -> None:
        """程序化设置开关：不发信号，滑块直接到位（不播放动画，避免刷新时状态看起来不一致）。"""
        self.switch.blockSignals(True)
        self.switch.setChecked(checked)
        self.switch.blockSignals(False)
        ind = getattr(self.switch, "indicator", None)
        if ind is not None and hasattr(ind, "slideAni"):
            ind.slideAni.stop()
            ind.setSliderX(25 if checked else 5)

    def revert(self) -> None:
        self._set_switch(not self.row.get("disabled"))

    def _switched(self, checked: bool) -> None:
        self.page.request_toggle(self, checked)

    # 绘制：悬停底色 + 行间分隔线
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._hover:
            p.setPen(Qt.NoPen)
            p.setBrush(resolve_color("TEXT", 14 if isDarkTheme() else 9))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 6, 6)
        elif not self.first:
            p.fillRect(QRectF(64, 0, self.width() - 80, 1), resolve_color("BORDER"))
        p.end()

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def contextMenuEvent(self, e) -> None:
        self.page.show_menu(self, e.globalPos())


# ---------------------------------------------------------------- 页面
class StartupPage(FeaturePage):
    FILTERS = (("all", "全部"), ("on", "已启用"), ("off", "已禁用"), ("missing", "文件缺失"))

    def __init__(self, parent=None):
        super().__init__("startup", "启动项",
                         "管理注册表 Run 键里的开机启动程序，支持禁用和恢复", parent)
        self.rows: list[dict] = []
        self._row_widgets: list[StartupRow] = []
        self._loaded_once = False
        self._admin = _is_admin()
        self._busy = False
        self._build_summary()
        self._build_list()

    # ------------------------------------------------------------ 构建
    def _build_summary(self) -> None:
        head = Card(padding=18, spacing=0)
        row = QHBoxLayout()
        row.setSpacing(14)
        glyph = ProgramIcon(44)
        row.addWidget(glyph, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.summary = SubtitleLabel("正在读取启动项…")
        col.addWidget(self.summary)
        self.sub = ElidedCaptionLabel("")
        self.sub.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        col.addWidget(self.sub)
        row.addLayout(col, 1)
        self.admin_pill = StatusPill("管理员" if self._admin else "标准权限",
                                     "green" if self._admin else "gray")
        self.admin_pill.setToolTip("以管理员身份运行，可以更改所有用户的启动项" if self._admin
                                   else "所有用户的启动项需要以管理员身份运行后才能更改")
        row.addWidget(self.admin_pill, 0, Qt.AlignVCenter)
        row.addSpacing(4)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        row.addWidget(self.refresh_btn, 0, Qt.AlignVCenter)
        head.body.addLayout(row)
        self.vbox.addWidget(head)

    def _build_list(self) -> None:
        c = Card("开机启动项", "右键打开位置或复制命令")
        self.list_card = c
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("搜索名称、命令或范围  Ctrl+F")
        self.search.setAccessibleName("搜索启动项")
        QShortcut(QKeySequence.Find, self).activated.connect(self._focus_search)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self._clear_filters,
                  context=Qt.WidgetWithChildrenShortcut)
        self.search.textChanged.connect(self._render)
        bar.addWidget(self.search, 1)
        self.filter = SegmentedWidget()
        for key, label in self.FILTERS:
            self.filter.addItem(key, label)
        self.filter.setCurrentItem("all")
        self.filter.setFixedWidth(300)
        self.filter.currentItemChanged.connect(lambda _k: self._render())
        bar.addWidget(self.filter)
        c.body.addLayout(bar)
        self.list_box = QWidget()
        self.list_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(0)
        c.body.addWidget(self.list_box)
        self.empty = EmptyState("正在读取启动项…", "", FIF.POWER_BUTTON, 170)
        c.body.addWidget(self.empty)
        self.clear_filters = PushButton("清空筛选")
        self.clear_filters.clicked.connect(self._clear_filters)
        self.clear_filters.hide()
        c.body.addWidget(self.clear_filters, 0, Qt.AlignHCenter)
        self.list_box.hide()
        self.vbox.addWidget(c)

    # ------------------------------------------------------------ 数据
    def _clear_filters(self):
        self.search.clear()
        self.filter.setCurrentItem("all")
        self._focus_search()

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()
        self.ensureWidgetVisible(self.search)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()

    def busy(self) -> bool:
        return self._busy

    def _set_busy(self, busy: bool) -> None:
        # 筛选时会复用行控件。写入完成并刷新路径前，避免重复提交旧记录。
        self._busy = busy
        self.refresh_btn.setEnabled(not busy)
        for widget in self._row_widgets:
            widget.set_busy(busy)

    def refresh(self) -> None:
        if self.busy():
            return
        self._set_busy(True)
        self.run(load_entries, self.loaded, on_error=self._load_failed)

    def _load_failed(self, msg: str) -> None:
        self._set_busy(False)
        for widget in self._row_widgets:
            widget.revert()
        self.status.setText(msg)
        if not self.rows:
            self.summary.setText("无法读取启动项")
            self.sub.setText(msg)
            self.empty.set_state("读取启动项失败", msg, FIF.INFO)

    def loaded(self, rows: list[dict]) -> None:
        self._set_busy(False)
        for row in rows:  # 兼容直接传入 startup_entries() 结果的调用方
            if "target" not in row:
                row["target"], row["exists"] = resolve_target(row.get("command", ""))
        self.rows = rows
        self._loaded_once = True
        self.status.setText("")
        self._update_summary()
        self._render()

    def _update_summary(self) -> None:
        rows = self.rows
        on = sum(not r.get("disabled") for r in rows)
        off = len(rows) - on
        machine = sum(r.get("scope") == MACHINE for r in rows)
        self.summary.setText(f"{on} 项已启用" + (f" · {off} 项已禁用" if off else "") if rows
                             else "没有启动项")
        parts = [f"共 {len(rows)} 项"]
        if machine:
            parts.append(f"{machine} 项属于所有用户" + ("" if self._admin else "，更改需要管理员权限"))
        missing = sum(bool(r.get("target")) and not r.get("exists", True) for r in rows)
        if missing:
            parts.append(f"{missing} 项指向的文件不存在")
        self.sub.setText(" · ".join(parts))

    def _visible_rows(self) -> list[dict]:
        key = self.filter.currentRouteKey() or "all"
        words = self.search.text().casefold().split()
        out = []
        for r in self.rows:
            if key == "on" and r.get("disabled") or key == "off" and not r.get("disabled"):
                continue
            if key == "missing" and not (r.get("target") and not r.get("exists", True)):
                continue
            if words:
                searchable = " ".join(str(r.get(field, "")) for field in ("name", "command", "target", "scope"))
                searchable = searchable.casefold()
                if not all(word in searchable for word in words):
                    continue
            out.append(r)
        return out

    def _render(self, *_):
        if not self._loaded_once:
            return
        rows = self._visible_rows()
        self.list_card.set_hint(f"{len(rows)} / {len(self.rows)} 项 · 右键定位")
        # 复用现有行控件，避免每次刷新都重建（图标已缓存）
        while len(self._row_widgets) < len(rows):
            w = StartupRow(self, rows[len(self._row_widgets)])
            self._row_widgets.append(w)
            self.list_lay.addWidget(w)
        # 输入筛选条件不会反复销毁/创建控件，仅在扫描结果确实减少时回收多余行。
        for w in self._row_widgets[len(self.rows):]:
            self.list_lay.removeWidget(w)
            w.hide()
            w.deleteLater()
        del self._row_widgets[len(self.rows):]
        for w in self._row_widgets[len(rows):]:
            w.hide()
        for i, (w, r) in enumerate(zip(self._row_widgets, rows)):
            w.first = i == 0
            w.set_row(r)
            w.show()
        self.list_box.setFixedHeight(len(rows) * StartupRow.HEIGHT)
        self.list_box.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.clear_filters.setVisible(bool(self.rows) and not rows)
        if not rows:
            if not self.rows:
                self.empty.set_state("没有启动项", "注册表 Run 键中没有开机自动运行的程序", FIF.POWER_BUTTON)
            elif self.search.text().strip():
                self.empty.set_state("没有匹配的启动项", "请更换关键词或切换到「全部」",
                                     FIF.SEARCH)
            else:
                label = dict(self.FILTERS).get(self.filter.currentRouteKey(), "")
                self.empty.set_state(f"没有{label}的启动项", "切换到「全部」查看其他项目", FIF.FILTER)

    # ------------------------------------------------------------ 操作
    def request_toggle(self, widget: StartupRow, enable: bool) -> None:
        row = widget.row
        if self.busy():
            widget.revert()
            return
        if enable == (not row.get("disabled")):
            return
        if row.get("scope") == MACHINE and not self._admin:
            widget.revert()
            msg = f"“{row.get('name')}”属于所有用户，请以管理员身份运行 Nebula Monitor 后再更改。"
            self.status.setText(msg)
            notify(self, "warning", "需要管理员权限", msg, 4000)
            return
        self._set_busy(True)
        verb = "恢复" if enable else "禁用"
        self.run(lambda: toggle_startup(row),
                 lambda _r: self._toggled(row, verb, enable),
                 on_error=lambda msg: self._toggle_failed(row, verb, msg))

    def _toggled(self, row: dict, verb: str, enable: bool) -> None:
        self._set_busy(False)
        row["disabled"] = not enable
        if "path" in row:
            suffix = r"\NebulaDisabled"
            row["path"] = row["path"].removesuffix(suffix) if enable else row["path"] + suffix
        self._update_summary()
        self._render()
        self.status.setText("")
        notify(self, "success", f"已{verb}启动项", str(row.get("name", "")), 1800)
        self.refresh()

    def _toggle_failed(self, row: dict, verb: str, msg: str) -> None:
        self._set_busy(False)
        self._render()
        if msg.startswith("PermissionError"):
            msg = f"没有权限更改“{row.get('name')}”，请以管理员身份运行后重试。"
        self.status.setText(f"{verb}失败：{msg}")
        notify(self, "error", f"{verb}启动项失败", msg, 4000)

    def show_menu(self, widget: StartupRow, pos: QPoint) -> None:
        row = widget.row
        menu = RoundMenu(parent=self)
        open_act = Action(FIF.FOLDER, "打开文件位置", triggered=lambda: open_location(row.get("target", "")))
        open_act.setEnabled(bool(row.get("exists")))
        menu.addAction(open_act)
        menu.addAction(Action(FIF.COPY, "复制命令", triggered=lambda: self.copy_command(row)))
        menu.addSeparator()
        enabled = not row.get("disabled")
        def toggle():
            if widget.row is row and widget.switch.isEnabled():
                widget.switch.setChecked(not enabled)
        action = Action(FIF.POWER_BUTTON, "禁用" if enabled else "恢复", triggered=toggle)
        action.setEnabled(widget.switch.isEnabled())
        menu.addAction(action)
        menu.exec(pos)
        menu.deleteLater()

    def copy_command(self, row: dict) -> None:
        QApplication.clipboard().setText(str(row.get("command", "")))
        notify(self, "success", "已复制启动命令", str(row.get("name", "")), 1800)

    # ------------------------------------------------------------ 生命周期
    def can_release(self) -> bool:
        return not any(w.isRunning() for w in self._tasks)

    def shutdown(self) -> None:
        for w in self._row_widgets:
            w.set_busy(True)


def open_location(path: str) -> None:
    if not path:
        return
    if os.path.isfile(path):
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"',
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    elif os.path.isdir(os.path.dirname(path)):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))
