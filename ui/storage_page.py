"""空间分析：只读扫描磁盘或文件夹，逐级查看目录占用与最大的文件。

- 起始视图：分区卡片（容量条）+ 常用位置 + 选择文件夹。
- 扫描视图：文件数 / 已统计大小 / 文件夹数 / 用时、当前路径、停止。
- 结果视图：面包屑 + 后退 / 上一级，按大小排序的文件夹列表（占比条），
  最大文件列表；右键「打开所在位置 / 复制路径」。从不删除任何内容。

扫描在后台线程进行（core.space_scan），不跟随联接点 / 符号链接，内存有界。
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import time
from datetime import datetime

import psutil
from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, QPoint, QSize, Signal, QEvent, QStandardPaths
from PySide6.QtGui import (
    QDesktopServices, QPainter, QColor, QFont, QFontMetrics, QPen, QPixmap, QPainterPath,
    QKeySequence, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGridLayout, QHBoxLayout, QSizePolicy, QToolTip,
    QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    Action, BodyLabel, BreadcrumbBar, CaptionLabel, CardWidget, FluentIcon as FIF,
    IndeterminateProgressBar, IndeterminateProgressRing, ProgressBar, PushButton,
    PrimaryPushButton, RoundMenu, StrongBodyLabel, SubtitleLabel, ToolTipFilter,
    SearchLineEdit, TransparentToolButton, isDarkTheme, qconfig,
)

from core.space_scan import ScanState, graft, scan
from ui.common import Card, StatusPill, notify
from ui.feature_base import FeaturePage
from ui.widgets import (
    ElidedCaptionLabel, ElidedStrongLabel, MiniBar, ValueLabel, num_font, resolve_color,
    status_spec, ui_font,
)

LIST_LIMIT = 200   # 文件夹列表最多显示的行数（其余合并成一行）
FILE_LIMIT = 100   # 最大文件列表行数


# ---------------------------------------------------------------- 格式化
def split_bytes(num: float) -> tuple[str, str]:
    """字节数 → (数值, 单位)，三位有效数字左右。"""
    value = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            break
        value /= 1024
    if unit == "B":
        return f"{int(value)}", unit
    if value < 10:
        return f"{value:.2f}", unit
    if value < 100:
        return f"{value:.1f}", unit
    return f"{value:.0f}", unit


def fmt_size(num: float) -> str:
    v, u = split_bytes(num)
    return f"{v} {u}"


def fmt_elapsed(sec: float) -> str:
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


_EXT_KINDS = {
    "image": ({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff", ".raw", ".psd", ".svg", ".ico"}, FIF.PHOTO, "CHART_GPU"),
    "video": ({".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}, FIF.VIDEO, "CHART_NET_UP"),
    "audio": ({".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a", ".wma", ".ape"}, FIF.MUSIC, "CHART_MEM"),
    "archive": ({".zip", ".rar", ".7z", ".tar", ".gz", ".xz", ".bz2", ".iso", ".img", ".cab", ".wim", ".vhd", ".vhdx"}, FIF.ZIP_FOLDER, "CHART_DISK"),
    "app": ({".exe", ".msi", ".dll", ".sys", ".appx", ".msix", ".apk"}, FIF.APPLICATION, "CHART_CPU"),
    "code": ({".py", ".js", ".ts", ".c", ".cpp", ".h", ".cs", ".java", ".go", ".rs", ".json", ".xml", ".html", ".css"}, FIF.CODE, "CHART_NET_DOWN"),
}


def file_icon(path: str):
    ext = os.path.splitext(path)[1].lower()
    for exts, icon, color in _EXT_KINDS.values():
        if ext in exts:
            return icon, color
    return FIF.DOCUMENT, "TEXT_SUB"


_PIX_CACHE: dict = {}


def icon_pixmap(icon, color: QColor, size: int, dpr: float) -> QPixmap:
    """FluentIcon → 着色位图（缓存，避免每次绘制都解析 SVG）。"""
    key = (icon.value if hasattr(icon, "value") else str(icon), color.name(), size, dpr)
    pix = _PIX_CACHE.get(key)
    if pix is None:
        pix = QPixmap(int(size * dpr), int(size * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        icon.render(p, QRectF(0, 0, size, size), fill=color.name())
        p.end()
        if len(_PIX_CACHE) > 256:
            _PIX_CACHE.clear()
        _PIX_CACHE[key] = pix
    return pix


def open_location(path: str) -> None:
    """在资源管理器中定位（文件选中；文件夹直接打开）。"""
    if os.path.isdir(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
    else:
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"',
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def copy_path(widget: QWidget, path: str) -> None:
    QApplication.clipboard().setText(os.path.normpath(path))
    notify(widget, "success", "已复制路径", path, 1800)


# ---------------------------------------------------------------- 分区信息
def _volume_label(root: str) -> str:
    try:
        buf = ctypes.create_unicode_buffer(261)
        if ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), buf, 261,
                                                       None, None, None, None, 0):
            return buf.value
    except Exception:  # noqa: BLE001
        pass
    return ""


def list_drives() -> list[dict]:
    drives = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        letter = part.mountpoint.rstrip("\\")
        removable = "removable" in part.opts
        label = _volume_label(part.mountpoint) or ("可移动磁盘" if removable else "本地磁盘")
        drives.append(dict(root=part.mountpoint, letter=letter, label=label, fstype=part.fstype,
                           total=usage.total, used=usage.used, free=usage.free,
                           percent=usage.percent, removable=removable))
    return drives


# ---------------------------------------------------------------- 布局辅助
class ResponsiveGrid(QWidget):
    """按可用宽度自动决定列数的网格；只在列数变化时重新排布。"""

    def __init__(self, min_col_width: int = 260, max_cols: int = 4, spacing: int = 12,
                 parent=None):
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(spacing)
        self.grid.setVerticalSpacing(spacing)
        self._min = min_col_width
        self._max = max_cols
        self._items: list[QWidget] = []
        self._cols = 0

    def widgets(self) -> list[QWidget]:
        return list(self._items)

    def set_widgets(self, widgets: list[QWidget]) -> None:
        for w in self._items:
            self.grid.removeWidget(w)
        self._items = list(widgets)
        self._cols = 0
        self._relayout()

    def _columns(self) -> int:
        sp = self.grid.horizontalSpacing()
        w = self.width() if self.width() > 50 else 1000
        return max(1, min(self._max, (w + sp) // (self._min + sp)))

    def _relayout(self) -> None:
        cols = self._columns()
        if cols == self._cols:
            return
        self._cols = cols
        for w in self._items:
            self.grid.removeWidget(w)
        for i, w in enumerate(self._items):
            self.grid.addWidget(w, i // cols, i % cols)
            w.show()
        for c in range(self._max):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._relayout()


class _Glyph(QWidget):
    """圆角底色 + 线性图标（自绘，随主题换色）。kind: drive / usb / folder。"""

    def __init__(self, kind: str, color: str = "PRIMARY", size: int = 40, parent=None):
        super().__init__(parent)
        self._kind, self._color = kind, color
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        c = resolve_color(self._color)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color(self._color, 46 if isDarkTheme() else 28))
        p.drawRoundedRect(r, 9, 9)
        s = r.width()
        pen = QPen(c, 1.7)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if self._kind in ("drive", "usb"):
            body = QRectF(s * .22, s * .34, s * .56, s * .34)
            p.drawRoundedRect(body, 3, 3)
            p.drawLine(QPoint(int(s * .30), int(s * .58)), QPoint(int(s * .52), int(s * .58)))
            p.setBrush(c)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(s * .63, s * .545, s * .07, s * .07))
            if self._kind == "usb":
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(s * .38, s * .22, s * .24, s * .12))
        else:
            icon = {"folder": FIF.FOLDER, "add": FIF.FOLDER_ADD, "home": FIF.HOME,
                    "download": FIF.DOWNLOAD, "photo": FIF.PHOTO, "video": FIF.VIDEO,
                    "doc": FIF.DOCUMENT, "desktop": FIF.TILES}.get(self._kind, FIF.FOLDER)
            pad = s * .27
            p.drawPixmap(QRectF(pad, pad, s - 2 * pad, s - 2 * pad).toRect(),
                         icon_pixmap(icon, c, int(s - 2 * pad), self.devicePixelRatioF()))
        p.end()


# ---------------------------------------------------------------- 起始视图卡片
class DriveCard(CardWidget):
    def __init__(self, info: dict, parent=None):
        super().__init__(parent)
        self.info = info
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(100)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(14)
        lay.addWidget(_Glyph("usb" if info["removable"] else "drive", "PRIMARY", 42), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = ElidedStrongLabel(f"{info['label']} ({info['letter']})")
        head.addWidget(title, 1)
        pct = CaptionLabel(f"{info['percent']:.0f}%")
        pct.setFont(num_font(12, QFont.Weight.DemiBold))
        head.addWidget(pct)
        col.addLayout(head)
        bar = MiniBar(status_spec(info["percent"]), height=6)
        bar.set_value(info["percent"])
        col.addWidget(bar)
        sub = ElidedCaptionLabel(f"可用 {fmt_size(info['free'])}，共 {fmt_size(info['total'])} · {info['fstype']}")
        sub.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        col.addWidget(sub)
        lay.addLayout(col, 1)
        self.setToolTip(f"扫描 {info['root']}（已用 {fmt_size(info['used'])}）")
        self.installEventFilter(ToolTipFilter(self, 400))


class PlaceCard(CardWidget):
    def __init__(self, kind: str, title: str, subtitle: str, path: str | None, parent=None):
        super().__init__(parent)
        self.path = path
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(64)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(12)
        lay.addWidget(_Glyph(kind, "CHART_DISK" if kind != "add" else "PRIMARY", 36))
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(ElidedStrongLabel(title))
        sub = ElidedCaptionLabel(subtitle, mode=Qt.ElideMiddle)
        sub.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        col.addWidget(sub)
        lay.addLayout(col, 1)


# ---------------------------------------------------------------- 统计块
class StatTile(QWidget):
    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        cap = CaptionLabel(label)
        cap.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        lay.addWidget(cap)
        self.value = ValueLabel("—", "", 24)
        lay.addWidget(self.value)

    def set(self, value: str, unit: str = "") -> None:
        self.value.set_value(value, unit)


# ---------------------------------------------------------------- 自绘列表
class SizeList(QWidget):
    """自绘的「图标 + 名称/副标题 + 占比条 + 大小」列表，支持悬停、点击、右键与键盘。

    行字典：icon, color, title, sub, size, pct(None=不画条), meta, clickable, tip, payload
    """

    activated = Signal(dict)
    context = Signal(dict, QPoint)

    ROW = 50
    HEAD = 30

    def __init__(self, mode: str = "folder", parent=None):
        super().__init__(parent)
        self._mode = mode
        self._rows: list[dict] = []
        self._hover = -1
        self._empty = "没有内容"
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._update_height()
        qconfig.themeChanged.connect(self.update)

    def set_rows(self, rows: list[dict], empty_text: str = "没有内容") -> None:
        self._rows = rows
        self._empty = empty_text
        self._hover = -1
        self._update_height()
        self.update()

    def _update_height(self) -> None:
        self.setFixedHeight(self.HEAD + (len(self._rows) * self.ROW if self._rows else 96))

    # 列位置
    def _cols(self) -> dict:
        w = self.width()
        right = w - 12
        chevron = 18 if self._mode == "folder" else 0
        size_w = 82
        size_r = right - chevron
        size_l = size_r - size_w
        if self._mode == "folder":
            bar_w = max(110, min(240, int(w * .2)))
            pct_w = 52
            pct_l = size_l - 16 - pct_w
            bar_l = pct_l - 8 - bar_w
            text_r = bar_l - 20
            return dict(size=(size_l, size_r), pct=(pct_l, pct_l + pct_w), bar=(bar_l, bar_l + bar_w),
                        text=(52, text_r), chevron=(right - 12, right))
        meta_w = 128 if w > 720 else 0
        meta_l = size_l - 20 - meta_w
        return dict(size=(size_l, size_r), meta=(meta_l, meta_l + meta_w), text=(52, meta_l - 20))

    def _row_at(self, pos) -> int:
        y = pos.y() - self.HEAD
        if y < 0 or not self._rows:
            return -1
        i = int(y // self.ROW)
        return i if 0 <= i < len(self._rows) else -1

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w = self.width()
        cols = self._cols()
        faint, sub, text = resolve_color("TEXT_FAINT"), resolve_color("TEXT_SUB"), resolve_color("TEXT")
        border = resolve_color("BORDER")
        # 表头
        p.setFont(ui_font(12))
        p.setPen(faint)
        hr = QRectF(0, 0, w, self.HEAD - 6)
        p.drawText(QRectF(cols["text"][0], 0, 200, hr.height()), Qt.AlignLeft | Qt.AlignVCenter, "名称")
        if self._mode == "folder":
            p.drawText(QRectF(cols["bar"][0], 0, cols["pct"][1] - cols["bar"][0], hr.height()),
                       Qt.AlignLeft | Qt.AlignVCenter, "占比")
        elif cols["meta"][1] > cols["meta"][0]:
            p.drawText(QRectF(cols["meta"][0], 0, cols["meta"][1] - cols["meta"][0], hr.height()),
                       Qt.AlignRight | Qt.AlignVCenter, "修改时间")
        p.drawText(QRectF(cols["size"][0] - 40, 0, cols["size"][1] - cols["size"][0] + 40, hr.height()),
                   Qt.AlignRight | Qt.AlignVCenter, "大小")
        p.fillRect(QRectF(0, self.HEAD - 1, w, 1), border)

        if not self._rows:
            p.setPen(faint)
            p.setFont(ui_font(13))
            p.drawText(QRectF(0, self.HEAD, w, self.height() - self.HEAD), Qt.AlignCenter, self._empty)
            p.end()
            return

        title_font = ui_font(13.5)
        sub_font = ui_font(11.5)
        size_font = num_font(13.5, QFont.Weight.DemiBold)
        pct_font = num_font(12)
        unit_font = ui_font(11)
        fm_t, fm_s = QFontMetrics(title_font), QFontMetrics(sub_font)
        dpr = self.devicePixelRatioF()
        clip = _e.rect()
        for i, row in enumerate(self._rows):
            y = self.HEAD + i * self.ROW
            if y > clip.bottom() or y + self.ROW < clip.top():
                continue
            rr = QRectF(4, y + 3, w - 8, self.ROW - 6)
            if i == self._hover and row.get("clickable", True):
                p.setPen(Qt.NoPen)
                p.setBrush(resolve_color("TEXT", 16 if isDarkTheme() else 10))
                p.drawRoundedRect(rr, 6, 6)
            elif i > 0:
                p.fillRect(QRectF(cols["text"][0], y, w - cols["text"][0] - 12, 1), resolve_color("BORDER", 150))
            # 图标
            color = resolve_color(row.get("color") or "TEXT_SUB")
            p.drawPixmap(QRectF(18, y + (self.ROW - 22) / 2, 22, 22).toRect(),
                         icon_pixmap(row["icon"], color, 22, dpr))
            # 名称 / 副标题
            tl, tr = cols["text"]
            tw = max(40, tr - tl)
            has_sub = bool(row.get("sub"))
            p.setFont(title_font)
            p.setPen(text if not row.get("muted") else sub)
            ty = y + (8 if has_sub else 0)
            th = 20 if has_sub else self.ROW
            p.drawText(QRectF(tl, ty, tw, th), Qt.AlignLeft | Qt.AlignVCenter,
                       fm_t.elidedText(row["title"], Qt.ElideRight, tw))
            if has_sub:
                p.setFont(sub_font)
                p.setPen(faint)
                p.drawText(QRectF(tl, y + 27, tw, 16), Qt.AlignLeft | Qt.AlignVCenter,
                           fm_s.elidedText(row["sub"], Qt.ElideMiddle, tw))
            # 占比条
            if self._mode == "folder" and row.get("pct") is not None:
                bl, br = cols["bar"]
                bh = 6
                by = y + (self.ROW - bh) / 2
                p.setPen(Qt.NoPen)
                p.setBrush(resolve_color("TRACK"))
                p.drawRoundedRect(QRectF(bl, by, br - bl, bh), 3, 3)
                fw = (br - bl) * max(0.0, min(1.0, row["pct"] / 100))
                if fw > 0.3:
                    p.setBrush(resolve_color(row.get("bar") or "PRIMARY"))
                    p.drawRoundedRect(QRectF(bl, by, max(fw, bh), bh), 3, 3)
                p.setFont(pct_font)
                p.setPen(sub)
                pl, pr = cols["pct"]
                pct = row["pct"]
                ptxt = "<0.1%" if 0 < pct < 0.1 else f"{pct:.1f}%"
                p.drawText(QRectF(pl, y, pr - pl, self.ROW), Qt.AlignRight | Qt.AlignVCenter, ptxt)
            if self._mode == "file" and cols["meta"][1] > cols["meta"][0] and row.get("meta"):
                ml, mr = cols["meta"]
                p.setFont(pct_font)
                p.setPen(sub)
                p.drawText(QRectF(ml, y, mr - ml, self.ROW), Qt.AlignRight | Qt.AlignVCenter, row["meta"])
            # 大小：数值 + 小单位，右对齐
            sl, sr = cols["size"]
            val, unit = split_bytes(row["size"])
            uw = 20  # 固定单位列宽，保证不同单位时数值仍右对齐成一列
            p.setFont(unit_font)
            p.setPen(faint)
            p.drawText(QRectF(sr - uw, y + 1, uw, self.ROW), Qt.AlignLeft | Qt.AlignVCenter, unit)
            p.setFont(size_font)
            p.setPen(text)
            p.drawText(QRectF(sl - 30, y, sr - uw - 3 - sl + 30, self.ROW), Qt.AlignRight | Qt.AlignVCenter, val)
            # 可进入的箭头
            if self._mode == "folder" and row.get("clickable"):
                cl, cr = cols["chevron"]
                cy = y + self.ROW / 2
                pen = QPen(faint if i != self._hover else sub, 1.5)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                path = QPainterPath()
                path.moveTo(cl + 4, cy - 4)
                path.lineTo(cl + 8, cy)
                path.lineTo(cl + 4, cy + 4)
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
        p.end()

    # 交互
    def mouseMoveEvent(self, e) -> None:
        i = self._row_at(e.position().toPoint())
        if i != self._hover:
            self._hover = i
            clickable = i >= 0 and self._rows[i].get("clickable", True)
            self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:
        if self._hover != -1 and not self.hasFocus():
            self._hover = -1
            self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        i = self._row_at(e.position().toPoint())
        if e.button() == Qt.LeftButton and i >= 0 and self._rows[i].get("clickable", True):
            self.activated.emit(self._rows[i])
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e) -> None:
        i = self._row_at(e.pos())
        if i >= 0 and self._rows[i].get("path"):
            self._hover = i
            self.update()
            self.context.emit(self._rows[i], e.globalPos())

    def keyPressEvent(self, e) -> None:
        n = len(self._rows)
        if not n:
            return super().keyPressEvent(e)
        if e.key() in (Qt.Key_Down, Qt.Key_Up):
            step = 1 if e.key() == Qt.Key_Down else -1
            self._hover = max(0, min(n - 1, (self._hover if self._hover >= 0 else -step) + step))
            self.update()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and 0 <= self._hover < n:
            if self._rows[self._hover].get("clickable", True):
                self.activated.emit(self._rows[self._hover])
        elif e.key() == Qt.Key_Menu and 0 <= self._hover < n:
            pos = self.mapToGlobal(QPoint(60, self.HEAD + self._hover * self.ROW + self.ROW // 2))
            self.context.emit(self._rows[self._hover], pos)
        else:
            super().keyPressEvent(e)

    def event(self, e) -> bool:
        if e.type() == QEvent.ToolTip:
            i = self._row_at(e.pos())
            if i >= 0 and self._rows[i].get("tip"):
                QToolTip.showText(e.globalPos(), self._rows[i]["tip"], self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)


# ---------------------------------------------------------------- 页面
class StoragePage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__("storage", "空间分析",
                         "只读扫描磁盘或文件夹，定位占用空间的目录和大文件", parent)
        self.status.hide()
        self.choose_btn = PushButton(FIF.FOLDER_ADD, "选择文件夹")
        self.choose_btn.clicked.connect(self.choose)
        self.actions.addWidget(self.choose_btn)

        self._state: ScanState | None = None
        self._scan_job: dict | None = None
        self._result = None
        self._current = None
        self._history: list = []
        self._drives: list[dict] = []
        self._result_time = "—"
        self._poll = QTimer(self)
        self._poll.setInterval(150)
        self._poll.timeout.connect(self._update_progress)

        self._build_start()
        self._build_scan()
        self._build_result()
        self._show_view("start")
        self._load_drives()

    # ------------------------------------------------------------ 构建
    def _build_start(self) -> None:
        self.start_view = QWidget()
        v = QVBoxLayout(self.start_view)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(16)
        c = Card("选择要分析的磁盘", "点击分区开始扫描 · 只读，不会修改任何文件")
        self.drive_hint = CaptionLabel("正在读取分区…")
        self.drive_hint.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        c.body.addWidget(self.drive_hint)
        self.drive_grid = ResponsiveGrid(280, 4)
        c.body.addWidget(self.drive_grid)
        v.addWidget(c)

        c = Card("常用位置", "也可以扫描任意文件夹，跳过目录联接点与符号链接")
        places = []
        loc = QStandardPaths.StandardLocation
        for kind, title, where in (("desktop", "桌面", loc.DesktopLocation),
                                   ("download", "下载", loc.DownloadLocation),
                                   ("doc", "文档", loc.DocumentsLocation),
                                   ("photo", "图片", loc.PicturesLocation),
                                   ("video", "视频", loc.MoviesLocation),
                                   ("home", "用户文件夹", loc.HomeLocation)):
            path = QStandardPaths.writableLocation(where)
            if path and os.path.isdir(path):
                card = PlaceCard(kind, title, os.path.normpath(path), path)
                card.clicked.connect(lambda p=path: self.start_scan(p))
                places.append(card)
        other = PlaceCard("add", "选择其他文件夹…", "浏览并选择任意文件夹", None)
        other.clicked.connect(self.choose)
        places.append(other)
        self.place_grid = ResponsiveGrid(220, 4)
        self.place_grid.set_widgets(places)
        c.body.addWidget(self.place_grid)
        v.addWidget(c)
        self.vbox.addWidget(self.start_view)

    def _build_scan(self) -> None:
        self.scan_view = Card(padding=20, spacing=14)
        head = QHBoxLayout()
        head.setSpacing(14)
        self.scan_ring = IndeterminateProgressRing(start=False)
        self.scan_ring.setFixedSize(30, 30)
        self.scan_ring.setStrokeWidth(3)
        head.addWidget(self.scan_ring, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.scan_title = SubtitleLabel("正在扫描")
        col.addWidget(self.scan_title)
        self.scan_path = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.scan_path.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        col.addWidget(self.scan_path)
        head.addLayout(col, 1)
        self.scan_pct = ValueLabel("", "", 20, "PRIMARY", Qt.AlignRight)
        self.scan_pct.setToolTip("按分区已用空间估算的进度")
        self.scan_pct.setFixedWidth(90)
        head.addWidget(self.scan_pct, 0, Qt.AlignVCenter)
        head.addSpacing(8)
        self.stop_btn = PushButton(FIF.CLOSE, "停止扫描")
        self.stop_btn.clicked.connect(self.stop_scan)
        head.addWidget(self.stop_btn, 0, Qt.AlignVCenter)
        self.scan_view.body.addLayout(head)

        self.scan_bar = ProgressBar()
        self.scan_bar.setRange(0, 1000)
        self.scan_busy = IndeterminateProgressBar(start=False)
        self.scan_view.body.addWidget(self.scan_bar)
        self.scan_view.body.addWidget(self.scan_busy)

        tiles = QHBoxLayout()
        tiles.setSpacing(24)
        self.t_files, self.t_bytes = StatTile("已扫描文件"), StatTile("已统计大小")
        self.t_dirs, self.t_time = StatTile("文件夹"), StatTile("用时")
        for t in (self.t_files, self.t_bytes, self.t_dirs, self.t_time):
            tiles.addWidget(t, 1)
        self.scan_view.body.addLayout(tiles)
        self.scan_current = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.scan_current.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        self.scan_view.body.addWidget(self.scan_current)
        self.vbox.addWidget(self.scan_view)

    def _build_result(self) -> None:
        self.result_view = QWidget()
        v = QVBoxLayout(self.result_view)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(16)

        nav = self.nav_card = Card(padding=16, spacing=12)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.back_btn = TransparentToolButton(FIF.LEFT_ARROW)
        self.back_btn.setToolTip("后退")
        self.back_btn.clicked.connect(self.go_back)
        self.up_btn = TransparentToolButton(FIF.UP)
        self.up_btn.setToolTip("上一级")
        self.up_btn.clicked.connect(self.go_up)
        for b in (self.back_btn, self.up_btn):
            b.installEventFilter(ToolTipFilter(b, 300))
            row.addWidget(b)
        row.addSpacing(6)
        self.crumbs = BreadcrumbBar()
        self.crumbs.setSpacing(6)
        self.crumbs.currentIndexChanged.connect(self._crumb_clicked)
        row.addWidget(self.crumbs, 1)
        self.open_btn = PushButton(FIF.FOLDER, "打开")
        self.open_btn.setToolTip("在资源管理器中打开当前文件夹")
        self.open_btn.clicked.connect(lambda: self._current and open_location(self._current.path))
        self.rescan_btn = PushButton(FIF.SYNC, "重新扫描")
        self.rescan_btn.clicked.connect(self.rescan_current)
        self.new_btn = PrimaryPushButton(FIF.SEARCH, "新的扫描")
        self.new_btn.clicked.connect(lambda: self._show_view("start"))
        for b in (self.open_btn, self.rescan_btn, self.new_btn):
            row.addWidget(b)
        nav.body.addLayout(row)

        summary = QHBoxLayout()
        summary.setSpacing(16)
        size_col = QVBoxLayout()
        size_col.setSpacing(0)
        cap = CaptionLabel("当前位置占用")
        cap.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        size_col.addWidget(cap)
        self.sum_size = ValueLabel("—", "", 30)
        self.sum_size.setMinimumWidth(112)
        size_col.addWidget(self.sum_size)
        summary.addLayout(size_col)
        self.sum_files, self.sum_dirs = StatTile("文件"), StatTile("文件夹")
        self.sum_share = StatTile("占扫描范围")
        for t in (self.sum_files, self.sum_dirs, self.sum_share):
            t.setMinimumWidth(78)
            summary.addWidget(t, 1, Qt.AlignBottom)
        self.partial_pill = StatusPill("部分结果", "amber")
        self.partial_pill.setToolTip("扫描被停止，显示的是已扫描部分")
        summary.addWidget(self.partial_pill, 0, Qt.AlignRight)
        self.sum_meta = ElidedCaptionLabel("")
        self.sum_meta.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        self.sum_meta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        nav.body.addLayout(summary)
        v.addWidget(nav)

        # 扫描中提示条：已有结果时刷新子目录，不抢走浏览能力
        self.scan_inline = Card(padding=14, spacing=10)
        ir = QHBoxLayout()
        ir.setSpacing(12)
        self.inline_ring = IndeterminateProgressRing(start=False)
        self.inline_ring.setFixedSize(26, 26)
        self.inline_ring.setStrokeWidth(3)
        ir.addWidget(self.inline_ring, 0, Qt.AlignVCenter)
        icol = QVBoxLayout()
        icol.setSpacing(1)
        self.inline_title = BodyLabel("正在扫描")
        icol.addWidget(self.inline_title)
        self.inline_path = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.inline_path.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        icol.addWidget(self.inline_path)
        ir.addLayout(icol, 1)
        self.inline_stats = CaptionLabel("")
        self.inline_stats.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        ir.addWidget(self.inline_stats, 0, Qt.AlignVCenter)
        ir.addSpacing(8)
        self.inline_stop = PushButton(FIF.CLOSE, "停止")
        self.inline_stop.clicked.connect(self.stop_scan)
        ir.addWidget(self.inline_stop, 0, Qt.AlignVCenter)
        self.scan_inline.body.addLayout(ir)
        self.inline_bar = ProgressBar()
        self.inline_bar.setRange(0, 1000)
        self.inline_bar.setVisible(False)
        self.scan_inline.body.addWidget(self.inline_bar)
        self.scan_inline.hide()
        v.addWidget(self.scan_inline)

        # 首次扫描：结果区先占位，扫完原地填内容（不再单独占一个没有导航的扫描页）
        self.scan_placeholder = Card(padding=32)
        self.ph_title = StrongBodyLabel("正在扫描")
        self.ph_title.setAlignment(Qt.AlignCenter)
        self.scan_placeholder.body.addWidget(self.ph_title)
        self.ph_label = BodyLabel("完成后这里会显示各文件夹的占用")
        self.ph_label.setAlignment(Qt.AlignCenter)
        self.ph_label.setWordWrap(True)
        self.scan_placeholder.body.addWidget(self.ph_label)
        self.scan_placeholder.hide()
        v.addWidget(self.scan_placeholder)

        self.search = SearchLineEdit()
        self.search.setPlaceholderText("筛选子文件夹和大文件路径  Ctrl+F")
        self.search.setAccessibleName("筛选扫描结果")
        self.search.textChanged.connect(self._filter_results)
        filters = QHBoxLayout()
        self.search.setMinimumWidth(320)
        filters.addWidget(self.search, 3)
        filters.addWidget(self.sum_meta, 2)
        v.addLayout(filters)
        QShortcut(QKeySequence.Find, self.result_view).activated.connect(self._focus_search)
        self.folder_card = Card("文件夹", "按大小排序 · 点击进入 · 右键更多操作")
        self.folder_list = SizeList("folder")
        self.folder_list.activated.connect(self._folder_activated)
        self.folder_list.context.connect(self._show_menu)
        self.folder_card.body.addWidget(self.folder_list)
        v.addWidget(self.folder_card)

        self.file_card = Card("最大的文件", "")
        self.file_list = SizeList("file")
        self.file_list.activated.connect(lambda r: open_location(r["path"]))
        self.file_list.context.connect(self._show_menu)
        self.file_card.body.addWidget(self.file_list)
        v.addWidget(self.file_card)
        self.vbox.addWidget(self.result_view)

    # ------------------------------------------------------------ 视图切换
    def _show_view(self, name: str) -> None:
        self._view_name = name
        self.start_view.setVisible(name == "start")
        self.scan_view.setVisible(name == "scan")
        self.result_view.setVisible(name == "result")
        self.choose_btn.setVisible(name != "scan")
        self.choose_btn.setEnabled(self._scan_job is None)
        self.rescan_btn.setEnabled(self._scan_job is None)
        self.search.setVisible(self._result is not None)
        self.sum_meta.setVisible(self._result is not None)
        # 扫描条只在结果视图里存在，离开结果视图就收起
        if hasattr(self, "scan_inline"):
            self.scan_inline.setVisible(name == "result" and self._scan_job is not None)
        if hasattr(self, "scan_placeholder"):
            first_scan = name == "result" and self._scan_job is not None and self._result is None
            self.scan_placeholder.setVisible(first_scan)
            # 导航条始终保留：扫描中也能用「上一级 / 后退」退回磁盘与文件夹选择
            self.folder_card.setVisible(not first_scan)
            self.file_card.setVisible(not first_scan)
        if name == "start":
            if self._drives_loaded_at and time.monotonic() - self._drives_loaded_at > 20:
                self._load_drives()
            self._add_resume_card()
        self._set_animating(self._scan_job is not None and name != "start")

    _drives_loaded_at = 0.0
    _view_name = "start"

    def _add_resume_card(self) -> None:
        """回到起始页时，如果有上次的结果，提供「返回结果」入口（放在常用位置首位）。"""
        if not hasattr(self, "_resume_card"):
            self._resume_card = PlaceCard("folder", "返回上次结果", "", None)
            self._resume_card.clicked.connect(lambda: self._show_view("result"))
        widgets = [w for w in self.place_grid.widgets() if w is not self._resume_card]
        if self._scan_job is not None:
            self._resume_card.findChildren(ElidedStrongLabel)[0].setText("查看扫描进度")
            self._resume_card.findChildren(ElidedCaptionLabel)[0].setText(self._scan_job["path"])
            widgets.insert(0, self._resume_card)
        elif self._result is not None:
            root = self._result.root
            self._resume_card.findChildren(ElidedStrongLabel)[0].setText("返回上次结果")
            self._resume_card.findChildren(ElidedCaptionLabel)[0].setText(
                f"{os.path.normpath(root.path)} · {fmt_size(root.size)}")
            widgets.insert(0, self._resume_card)
        else:
            self._resume_card.hide()
        self.place_grid.set_widgets(widgets)

    # ------------------------------------------------------------ 分区
    def _load_drives(self) -> None:
        self.run(list_drives, self._drives_loaded, on_error=self._drives_failed)

    def _drives_loaded(self, drives: list[dict]) -> None:
        self._drives = drives
        self._drives_loaded_at = time.monotonic()
        old = self.drive_grid.widgets()
        cards = []
        for d in drives:
            card = DriveCard(d)
            card.clicked.connect(lambda r=d["root"]: self.start_scan(r))
            cards.append(card)
        self.drive_grid.set_widgets(cards)
        for w in old:
            w.deleteLater()
        self.drive_hint.setVisible(not drives)
        self.drive_hint.setText("没有找到可扫描的分区，请选择文件夹")

    def _drives_failed(self, msg: str) -> None:
        self.drive_hint.setText(f"读取分区失败：{msg}")

    def _show_scan_nav(self, path: str) -> None:
        """首次扫描期间：导航条显示扫描目标，上一级/后退退到磁盘与文件夹选择。"""
        self._crumb_lock = True
        for item in self.crumbs.items:
            item.hide()
        self.crumbs.clear()
        self.crumbs.addItem("0", path.rstrip("\\") if path.endswith("\\") and len(path) > 3 else path)
        self._crumb_lock = False
        self.sum_size.set_value("—", "")
        self.sum_files.set("—")
        self.sum_dirs.set("—")
        self.sum_share.set("—", "%")
        self.sum_meta.setText("正在统计目录占用…")
        self.partial_pill.hide()
        self.back_btn.setEnabled(True)
        self.up_btn.setEnabled(True)
        self.open_btn.setEnabled(False)   # 还没有当前目录可打开

    # ------------------------------------------------------------ 扫描
    def choose(self) -> None:
        start = self._current.path if self._current is not None else ""
        root = QFileDialog.getExistingDirectory(self, "选择要分析的文件夹", start)
        if root:
            self.start_scan(root)

    def start_scan(self, path: str, graft_node=None) -> None:
        if self._scan_job is not None:
            self._show_view("result")
            notify(self, "info", "已有扫描正在进行", "可先停止本次扫描，再选择其他位置。")
            return
        path = os.path.normpath(path)
        if os.path.splitdrive(path)[1] in ("", "\\") and not path.endswith("\\"):
            path += "\\"
        expect = None
        if graft_node is not None:
            expect = graft_node.size
        else:
            for d in self._drives:
                if os.path.normcase(d["root"]) == os.path.normcase(path):
                    expect = d["used"]
        state = ScanState()
        self._state = state
        self._scan_job = dict(path=path, node=graft_node, expect=expect)
        self.scan_title.setText("正在扫描" if graft_node is None else "正在展开文件夹")
        self.scan_path.setText(path)
        self.scan_current.setText("准备中…")
        self.scan_bar.setVisible(bool(expect))
        self.scan_bar.setValue(0)
        self.scan_busy.setVisible(not expect)
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText("停止扫描")
        self.inline_stop.setEnabled(True)
        self.inline_stop.setText("停止")
        if self._result is not None:
            # 已有结果：就地刷新，保留面包屑 / 后退 / 上一级，扫描条浮在顶部
            self.inline_title.setText("正在重新扫描" if graft_node is None else "正在展开文件夹")
            self.inline_path.setText(path)
            self.inline_stats.setText("准备中…")
            self.inline_bar.setVisible(bool(expect))
            self.inline_bar.setValue(0)
        else:
            # 首次扫描：同样停在结果视图，只显示占位与进度，可随时点「新的扫描」离开
            self.inline_title.setText("正在扫描")
            self.inline_path.setText(path)
            self.inline_stats.setText("准备中…")
            self.inline_bar.setVisible(bool(expect))
            self.inline_bar.setValue(0)
            self.ph_title.setText("正在扫描")
            self.ph_label.setText(f"{path}\n完成后这里会显示各文件夹的占用")
            self._show_scan_nav(path)
        self._show_view("result")
        self._update_progress()
        self._set_animating(True)
        self.run(lambda: scan(path, state), self._scan_done, on_error=self._scan_failed)

    def _set_animating(self, on: bool) -> None:
        on = on and self._scan_job is not None and self.isVisible()
        if on:
            if self.scan_view.isVisible():
                self.scan_ring.start()
            if self.scan_busy.isVisible():
                self.scan_busy.start()
            if self.scan_inline.isVisible():
                self.inline_ring.start()
            self._poll.start()
        else:
            self.scan_ring.stop()
            self.scan_busy.stop()
            self.inline_ring.stop()
            self._poll.stop()

    def stop_scan(self) -> None:
        if self._state is not None:
            self._state.cancel.set()
            for btn in (self.stop_btn, self.inline_stop):
                btn.setEnabled(False)
                btn.setText("正在停止…")

    def _update_progress(self) -> None:
        s, job = self._state, self._scan_job
        if s is None or job is None:
            return
        self.t_files.set(f"{s.files:,}")
        v, u = split_bytes(s.bytes)
        self.t_bytes.set(v, u)
        self.t_dirs.set(f"{s.dirs:,}")
        self.t_time.set(fmt_elapsed(s.elapsed))
        if s.current:
            self.scan_current.setText(s.current)
        if job["expect"]:
            permille = min(990, int(s.bytes * 1000 / max(1, job["expect"])))
            self.scan_bar.setValue(permille)
            self.scan_pct.set_value(f"{permille / 10:.0f}", "%")
        else:
            self.scan_pct.set_value("", "")
        if self.scan_inline.isVisible():
            v2, u2 = split_bytes(s.bytes)
            self.inline_stats.setText(f"{s.files:,} 文件 · {v2}{u2}")
            if job["expect"]:
                self.inline_bar.setValue(min(990, int(s.bytes * 1000 / max(1, job["expect"]))))

    def _scan_done(self, result) -> None:
        job, self._scan_job = self._scan_job, None
        self._set_animating(False)
        node = job["node"] if job else None
        if node is not None:
            if result.cancelled:
                notify(self, "info", "已停止展开", "保留原有结果")
                self._show_view(self._view_name)
                return
            graft(node, result)
            self._show_view(self._view_name)
            # 不强行把用户拽回被展开的文件夹：停在原处只刷新列表
            if self._current is None:
                self.navigate(node)
            else:
                self.navigate(self._current, push=False)
            return
        self._result = result
        self._result_time = datetime.now().strftime("%H:%M")
        self._history.clear()
        # 留在磁盘列表时也要同步当前目录，否则「返回上次结果」会展示旧内容。
        self._show_view(self._view_name)
        self.navigate(result.root, push=False)
        if result.cancelled:
            notify(self, "warning", "扫描已停止", "显示的是已扫描的部分结果")
        else:
            notify(self, "success", "扫描完成",
                   f"{result.files:,} 个文件，共 {fmt_size(result.bytes)}，用时 {fmt_elapsed(result.elapsed)}")

    def _scan_failed(self, msg: str) -> None:
        self._scan_job = None
        self._set_animating(False)
        notify(self, "error", "无法扫描", msg, 4000)
        self._show_view(self._view_name if self._result is not None else "start")

    # ------------------------------------------------------------ 导航
    def navigate(self, node, push: bool = True) -> None:
        if push and self._current is not None and node is not self._current:
            self._history.append(self._current)
            del self._history[:-50]
        if node is not self._current:
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            if self._view_name == "result":
                self.verticalScrollBar().setValue(0)
        self._current = node
        self._render()

    def go_back(self) -> None:
        while self._history:
            node = self._history.pop()
            if self._result is not None and node.ancestors()[0] is self._result.root:
                self.navigate(node, push=False)
                return
        # 没有可后退的历史（或还没出结果）：退回磁盘与文件夹选择
        if self._current is None or self._current.parent is None:
            self._show_view("start")

    def go_up(self) -> None:
        if self._current is not None and self._current.parent is not None:
            self.navigate(self._current.parent)
            return
        # 已经在扫描根目录：退到磁盘与文件夹选择，扫描继续在后台进行
        self._show_view("start")

    def _crumb_clicked(self, index: int) -> None:
        if self._current is None or getattr(self, "_crumb_lock", False):
            return
        chain = self._current.ancestors()
        if 0 <= index < len(chain) - 1:
            self.navigate(chain[index])

    def rescan_current(self) -> None:
        node = self._current
        if node is None:
            return
        if node.parent is None:
            self.start_scan(node.path)
        else:
            self.start_scan(node.path, graft_node=node)

    def _folder_activated(self, row: dict) -> None:
        node = row.get("node")
        if node is None:
            return
        if node.complete:
            self.navigate(node)
        else:
            if self._scan_job is not None:
                notify(self, "info", "正在扫描", "等当前扫描结束后再进入该文件夹", 2500)
                return
            self.start_scan(node.path, graft_node=node)

    # ------------------------------------------------------------ 渲染
    def _render(self) -> None:
        node, result = self._current, self._result
        if node is None or result is None:
            return
        chain = node.ancestors()
        self._crumb_lock = True
        for item in self.crumbs.items:
            item.hide()  # clear() 只是 deleteLater，先隐藏避免与新项重叠
        self.crumbs.clear()
        for i, n in enumerate(chain):
            text = os.path.normpath(n.name) if i == 0 else n.name
            self.crumbs.addItem(str(i), text.rstrip("\\") if i == 0 and len(text) > 3 else text)
        self.crumbs.setCurrentIndex(len(chain) - 1)
        self._crumb_lock = False
        self.back_btn.setEnabled(bool(self._history) or node.parent is None)
        self.up_btn.setEnabled(True)   # 根目录时点击回到磁盘与文件夹选择
        self.open_btn.setEnabled(True)
        self.up_btn.setToolTip("返回上一级" if node.parent is not None else "返回磁盘与文件夹选择")

        v, u = split_bytes(node.size)
        self.sum_size.set_value(v, u)
        self.sum_files.set(f"{node.files:,}")
        self.sum_dirs.set(f"{node.dirs:,}")
        total = max(1, result.root.size)
        share = node.size * 100 / total
        self.sum_share.set(f"{share:.1f}" if node.parent is not None else "100", "%")
        self.partial_pill.setVisible(result.cancelled)
        meta = [f"扫描于 {self._result_time}",
                f"用时 {fmt_elapsed(result.elapsed)}"]
        if result.skipped:
            meta.append(f"{result.skipped:,} 项无法读取")
        self.sum_meta.setText(" · ".join(meta))
        self._filter_results()

    def _focus_search(self):
        if self.search.isVisible():
            self.search.setFocus()
            self.search.selectAll()
            self.ensureWidgetVisible(self.search)

    def _filter_results(self):
        node = self._current
        if node is None:
            return
        query = self.search.text().strip().casefold()

        # 文件夹列表
        base = max(1, node.size)
        rows = []
        children = node.sorted_children()
        if query:
            children = [child for child in children if query in child.name.casefold()]
        for child in children[:LIST_LIMIT]:
            parts = [f"{child.files:,} 个文件"]
            if child.dirs:
                parts.append(f"{child.dirs:,} 个文件夹")
            if child.error:
                parts = ["无法访问"]
            elif not child.complete:
                parts.append("点击展开详细")
            rows.append(dict(icon=FIF.FOLDER, color="CHART_DISK", title=child.name, sub=" · ".join(parts),
                             size=child.size, pct=child.size * 100 / base, clickable=not child.error,
                             path=child.path, node=child, kind="dir",
                             tip=f"{os.path.normpath(child.path)}\n{fmt_size(child.size)}"))
        rest = children[LIST_LIMIT:]
        if rest:
            rs = sum(c.size for c in rest)
            rows.append(dict(icon=FIF.MORE, color="TEXT_FAINT", title=f"其余 {len(rest):,} 个文件夹",
                             sub="较小的文件夹已合并显示", size=rs, pct=rs * 100 / base,
                             clickable=False, muted=True, bar="TEXT_FAINT"))
        if node.own_files and not query:
            label = "此文件夹中的文件" if node.complete else "此文件夹中的文件及更深层内容"
            rows.append(dict(icon=FIF.DOCUMENT, color="TEXT_FAINT", title=label,
                             sub=f"{node.own_files:,} 个文件", size=node.own_size,
                             pct=node.own_size * 100 / base, clickable=False, muted=True,
                             bar="TEXT_FAINT"))
        rows.sort(key=lambda r: r["size"], reverse=True)
        empty = "无法访问此文件夹" if node.error else "此文件夹是空的"
        if query:
            empty = "没有匹配的子文件夹"
        self.folder_list.set_rows(rows, empty)
        self.folder_card.set_hint(f"{len(children):,} 个子文件夹 · 按大小排序 · 点击进入 · 右键更多操作"
                                  if children else "")

        files = node.find_top()
        if query:
            files = [entry for entry in files if query in entry[1].casefold()]
        frows = []
        here = node.path
        for size, path, mtime in files[:FILE_LIMIT]:
            icon, color = file_icon(path)
            stamp = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M") if mtime else ""
            try:
                rel = os.path.relpath(os.path.dirname(path), here)
            except ValueError:
                rel = os.path.dirname(path)
            where = "位于当前文件夹" if rel == "." else "…\\" + rel
            frows.append(dict(icon=icon, color=color, title=os.path.basename(path),
                              sub=where, size=size, meta=stamp, path=path,
                              kind="file", tip=f"{path}\n{fmt_size(size)} · 修改于 {stamp}"))
        self.file_list.set_rows(frows, "大文件列表中没有匹配项" if query else "大文件列表中没有此位置的文件")
        self.file_card.set_hint(f"前 {len(frows)} 个 · 点击在资源管理器中定位 · 右键复制路径" if frows else "")

    # ------------------------------------------------------------ 右键菜单
    def _show_menu(self, row: dict, pos: QPoint) -> None:
        path = row["path"]
        menu = RoundMenu(parent=self)
        if row.get("kind") == "dir":
            if row.get("clickable"):
                menu.addAction(Action(FIF.RIGHT_ARROW, "进入", triggered=lambda: self._folder_activated(row)))
            menu.addAction(Action(FIF.FOLDER, "在资源管理器中打开",
                                  triggered=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(path))))
        menu.addAction(Action(FIF.VIEW, "打开所在位置", triggered=lambda: open_location_select(path)))
        menu.addAction(Action(FIF.COPY, "复制路径", triggered=lambda: copy_path(self, path)))
        menu.exec(pos)
        menu.deleteLater()

    # ------------------------------------------------------------ 生命周期
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._set_animating(self._view_name != "start")

    def hideEvent(self, e) -> None:
        self._set_animating(False)
        super().hideEvent(e)

    def can_release(self) -> bool:
        return self._scan_job is None

    def shutdown(self) -> None:
        if self._state is not None:
            self._state.cancel.set()
        self._poll.stop()


def open_location_select(path: str) -> None:
    """总是在父文件夹中选中该项（文件夹也一样）。"""
    subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"',
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
