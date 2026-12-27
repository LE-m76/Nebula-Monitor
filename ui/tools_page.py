"""实用工具页：图片格式批量转换（PNG / JPEG / WEBP / BMP / TIFF）。

- 左侧：拖放区（虚线圆角框，点击选择）→ 添加文件后切换为文件列表
  （缩略图 / 文件名 / 大小 / 状态 / 移除）。
- 右侧：输出设置（格式、质量、长边限制、子文件夹、EXIF、输出位置）与开始按钮。
- 转换在 ``TaskWorker`` 后台线程逐张执行，逐行更新状态；原文件永不覆盖。
"""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import Qt, QRectF, QSize, QUrl, QEvent, Signal, QTimer
from PySide6.QtGui import (
    QColor, QDesktopServices, QIcon, QImage, QImageReader, QPainter, QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QButtonGroup, QFileDialog, QHBoxLayout, QHeaderView,
    QSizePolicy, QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon as FIF, IconWidget, InfoBar,
    InfoBarPosition, PrimaryPushButton, ProgressBar, PushButton, RadioButton,
    SegmentedWidget, Slider, SpinBox, StrongBodyLabel, SubtitleLabel,
    SwitchButton, IndicatorPosition, TableWidget, TransparentPushButton,
    isDarkTheme, qconfig,
)

from ui import theme
from ui.common import BasePage, Card, StatusPill, TaskWorker, hline, notify
from core import image_convert
from core.config import get_settings

THUMB = 32
FORMAT_NOTES = {
    "PNG": "无损压缩，支持透明，适合截图与图标",
    "JPEG": "有损压缩，体积小，适合照片；透明区域填充白色",
    "WEBP": "有损压缩，体积最小，支持透明，现代浏览器通用",
    "BMP": "无压缩位图，体积最大，仅用于兼容旧软件",
    "TIFF": "LZW 无损压缩，适合印刷与归档",
}
INPUT_FILTER = "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.ico)"


# ================================================================ 工具函数
def fmt_size(n: int) -> str:
    """统一的体积格式：数字 + 空格 + 单位。"""
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.0f} KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024 ** 3:.2f} GB"


def load_thumbs(paths: list[str], cancel=None) -> list[tuple[str, QImage]]:
    """后台线程：用 QImageReader 按缩略尺寸解码（QImage 可跨线程）。"""
    out = []
    for p in paths:
        if cancel is not None and cancel.is_set():
            break
        try:
            reader = QImageReader(p)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid() and max(size.width(), size.height()) > THUMB * 2:
                reader.setScaledSize(size.scaled(THUMB * 2, THUMB * 2, Qt.KeepAspectRatio))
            img = reader.read()
            if not img.isNull():
                out.append((p, img))
        except Exception:  # noqa: BLE001
            pass
    return out


def square_icon(img: QImage) -> QIcon:
    """把缩略图居中裁成圆角方块。"""
    dpr = 2
    side = THUMB * dpr
    pm = QPixmap(side, side)
    pm.fill(Qt.transparent)
    scaled = img.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, side, side), 6 * dpr, 6 * dpr)
    p.setClipPath(path)
    p.drawImage((side - scaled.width()) // 2, (side - scaled.height()) // 2, scaled)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return QIcon(pm)


class ElidedLabel(CaptionLabel):
    """单行文字，放不下时中间省略为 …，完整内容放进 tooltip。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(1)
        self._apply()

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        self._apply()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._apply()

    def _apply(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideMiddle, max(self.width(), 10))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


# ================================================================ 拖放区
class DropZone(QWidget):
    """虚线圆角框：图标 + 主提示 + 说明 + 两个选择按钮；整块可点击。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover = False
        self._drag = False
        self.setMinimumHeight(256)
        self.setCursor(Qt.PointingHandCursor)
        qconfig.themeChanged.connect(self.update)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(0)
        lay.addStretch(1)
        icon = IconWidget(FIF.PHOTO, self)
        icon.setFixedSize(44, 44)
        lay.addWidget(icon, 0, Qt.AlignHCenter)
        lay.addSpacing(16)
        title = SubtitleLabel("拖入图片或文件夹", self)
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title, 0, Qt.AlignHCenter)
        lay.addSpacing(6)
        sub = BodyLabel("或点击此处选择图片", self)
        sub.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub, 0, Qt.AlignHCenter)
        lay.addSpacing(18)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        self.files_btn = PrimaryPushButton(FIF.PHOTO, "选择图片", self)
        self.dir_btn = PushButton(FIF.FOLDER_ADD, "选择文件夹", self)
        btns.addWidget(self.files_btn)
        btns.addWidget(self.dir_btn)
        btns.addStretch(1)
        lay.addLayout(btns)
        lay.addSpacing(18)
        fmt = CaptionLabel("支持 PNG、JPG、WEBP、BMP、GIF、TIFF、ICO", self)
        fmt.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        fmt.setAlignment(Qt.AlignCenter)
        lay.addWidget(fmt, 0, Qt.AlignHCenter)
        lay.addStretch(1)

    def set_drag_active(self, on: bool) -> None:
        self._drag = on
        self.update()

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        active = self._drag or self._hover
        accent = QColor(theme.accent())
        if active:
            fill = QColor(accent)
            fill.setAlpha(26 if isDarkTheme() else 16)
        else:
            fill = QColor(255, 255, 255, 8) if isDarkTheme() else QColor(0, 0, 0, 6)
        pen = QPen(accent if active else QColor(theme.BORDER_STRONG), 1.6)
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([5, 4])
        p.setPen(pen)
        p.setBrush(fill)
        p.drawRoundedRect(r, 10, 10)
        p.end()


# ================================================================ 页面
class ImageConversionPanel(QWidget):
    chip_changed = Signal(str, str)
    COLS = ("文件", "大小", "结果", "状态", "")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        cfg = get_settings()
        self._loading = True
        self._fmt = "WEBP"
        self._out_dir = ""
        # files: {"path", "size", "status", "detail", "dst"}
        self._files: list[dict] = []
        self._index: dict[str, int] = {}
        self._thumbs: dict[str, QIcon] = {}
        self._workers: list[TaskWorker] = []
        self._collecting = False
        self._thumb_cancel = threading.Event()
        self._photo_icon = FIF.PHOTO.icon()
        self._pending = []
        self._add_timer = QTimer(self)
        self._add_timer.setSingleShot(True)
        self._add_timer.timeout.connect(self._append_batch)
        self._job: TaskWorker | None = None
        self._cancel = threading.Event()
        self._live: list = []
        self._custom_dir = cfg.convert_dir

        self.columns = QBoxLayout(QBoxLayout.TopToBottom, self)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(16)
        self.source_card = self._build_source()
        self.options_card = self._build_options()
        self.columns.addWidget(self.source_card, 1, Qt.AlignTop)
        self.columns.addWidget(self.options_card, 0, Qt.AlignTop)

        self.setAcceptDrops(True)
        self.installEventFilter(self)
        qconfig.themeChanged.connect(self._recolor_status)

        self._load_options()
        self._refresh_state()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Leave space for the file table and its action buttons before using two columns.
        width = event.size().width()
        if width >= 880:
            self.columns.setDirection(QBoxLayout.LeftToRight)
            self.options_card.setFixedWidth(min(392, max(300, width // 3)))
        else:
            self.columns.setDirection(QBoxLayout.TopToBottom)
            self.options_card.setMinimumWidth(0)
            self.options_card.setMaximumWidth(16777215)

    # ------------------------------------------------------------ 来源卡片
    def _build_source(self) -> QWidget:
        card = Card("待转换图片", icon=FIF.PHOTO)
        self.count_pill = StatusPill("0 张", "gray")
        card.head.insertWidget(card.head.indexOf(card.hint_label) + 1, self.count_pill)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.add_btn = PushButton(FIF.ADD, "添加图片")
        self.add_btn.clicked.connect(self._pick_files)
        self.add_dir_btn = PushButton(FIF.FOLDER_ADD, "添加文件夹")
        self.add_dir_btn.clicked.connect(self._pick_dir)
        self.clear_btn = TransparentPushButton(FIF.DELETE, "清空")
        self.clear_btn.clicked.connect(self._clear)
        for b in (self.add_btn, self.add_dir_btn, self.clear_btn):
            actions.addWidget(b)
        actions.addStretch(1)
        self.actions_box = QWidget()
        self.actions_box.setLayout(actions)
        actions.setContentsMargins(0, 0, 0, 0)
        card.body.addWidget(self.actions_box)

        self.stack = QStackedWidget()
        self.drop = DropZone()
        self.drop.clicked.connect(self._pick_files)
        self.drop.files_btn.clicked.connect(self._pick_files)
        self.drop.dir_btn.clicked.connect(self._pick_dir)
        self.stack.addWidget(self.drop)

        self.table = TableWidget()
        self.table.setColumnCount(len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setIconSize(QSize(THUMB, THUMB))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setMinimumHeight(260)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, w in ((1, 84), (2, 136), (3, 76), (4, 44)):
            hh.setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, w)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col in (1, 2):
            self.table.horizontalHeaderItem(col).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.installEventFilter(self)
        self.table.cellActivated.connect(self._open_result)
        self.table.cellClicked.connect(self._cell_clicked)
        self.stack.addWidget(self.table)
        card.body.addWidget(self.stack, 1)

        self.list_hint = CaptionLabel("双击已完成的图片打开输出目录，按 Delete 移出列表")
        self.list_hint.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        card.body.addWidget(self.list_hint)
        return card

    # ------------------------------------------------------------ 设置卡片
    @staticmethod
    def _caption(text: str = "") -> CaptionLabel:
        lab = CaptionLabel(text)
        lab.setTextColor(QColor("#6B7280"), QColor("#9AA3B2"))
        lab.setWordWrap(True)
        return lab

    @staticmethod
    def _field_row(label: str, right: QWidget | None = None) -> tuple[QHBoxLayout, BodyLabel]:
        row = QHBoxLayout()
        row.setSpacing(8)
        lab = BodyLabel(label)
        row.addWidget(lab)
        row.addStretch(1)
        if right is not None:
            row.addWidget(right)
        return row, lab

    def _build_options(self) -> QWidget:
        card = Card("输出设置", icon=FIF.SETTING, spacing=10)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        b = card.body

        # 目标格式
        row, _ = self._field_row("目标格式")
        b.addLayout(row)
        self.fmt_seg = SegmentedWidget()
        for name in image_convert.FORMATS:
            self.fmt_seg.addItem(name, name, onClick=lambda _checked=False, n=name: self._on_format(n))
        b.addWidget(self.fmt_seg)
        self.fmt_note = self._caption()
        b.addWidget(self.fmt_note)
        b.addWidget(hline())

        # 质量
        self.q_val = StrongBodyLabel("88")
        self.q_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.q_val.setFixedWidth(self.q_val.fontMetrics().horizontalAdvance("100") + 8)
        row, self.q_label = self._field_row("质量", self.q_val)
        b.addLayout(row)
        self.q_slider = Slider(Qt.Horizontal)
        self.q_slider.setRange(40, 100)
        self.q_slider.valueChanged.connect(self._on_quality)
        self.q_slider.sliderReleased.connect(self._save_options)
        b.addWidget(self.q_slider)
        self.q_note = self._caption()
        b.addWidget(self.q_note)
        b.addWidget(hline())

        # 长边限制
        self.size_spin = SpinBox()
        self.size_spin.setRange(0, 20000)
        self.size_spin.setSingleStep(256)
        self.size_spin.setSpecialValueText("不限制")
        self.size_spin.setSuffix(" px")
        self.size_spin.setFixedWidth(150)
        self.size_spin.valueChanged.connect(lambda _v: self._save_options())
        row, _ = self._field_row("长边限制", self.size_spin)
        b.addLayout(row)
        b.addWidget(self._caption("长边超过该值时等比缩小，0 表示保持原尺寸"))
        b.addWidget(hline())

        # 开关
        self.recursive_sw = SwitchButton("关", None, IndicatorPosition.RIGHT)
        self.exif_sw = SwitchButton("关", None, IndicatorPosition.RIGHT)
        for sw in (self.recursive_sw, self.exif_sw):
            sw.setOnText("开")
            sw.setOffText("关")
            sw.checkedChanged.connect(lambda _on: self._save_options())
        row, _ = self._field_row("包含子文件夹", self.recursive_sw)
        b.addLayout(row)
        row, self.exif_label = self._field_row("保留 EXIF 信息", self.exif_sw)
        b.addLayout(row)
        self.exif_note = self._caption()
        b.addWidget(self.exif_note)
        b.addWidget(hline())

        # 输出位置
        row, _ = self._field_row("输出位置")
        b.addLayout(row)
        self.same_radio = RadioButton("原图所在目录")
        self.custom_radio = RadioButton("指定目录")
        grp = QButtonGroup(card)
        grp.addButton(self.same_radio)
        grp.addButton(self.custom_radio)
        radios = QHBoxLayout()
        radios.setSpacing(16)
        radios.addWidget(self.same_radio)
        radios.addWidget(self.custom_radio)
        radios.addStretch(1)
        b.addLayout(radios)
        self.same_radio.toggled.connect(self._on_dir_mode)
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        self.dir_label = ElidedLabel()
        dir_row.addWidget(self.dir_label, 1)
        self.browse_btn = PushButton(FIF.FOLDER, "浏览…")
        self.browse_btn.clicked.connect(self._pick_out_dir)
        dir_row.addWidget(self.browse_btn)
        b.addLayout(dir_row)

        b.addSpacing(6)
        # 进度与执行
        self.progress = ProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.hide()
        b.addWidget(self.progress)
        self.status = ElidedLabel()
        b.addWidget(self.status)
        self.run_btn = PrimaryPushButton(FIF.PLAY, "开始转换")
        self.run_btn.setMinimumHeight(36)
        self.run_btn.clicked.connect(self._run_or_cancel)
        b.addWidget(self.run_btn)
        foot = self._caption("原文件不会被修改；目标重名时自动追加序号")
        b.addWidget(foot)
        b.addStretch(1)
        return card

    # ------------------------------------------------------------ 选项
    def _load_options(self) -> None:
        cfg = get_settings()
        fmt = cfg.convert_format.upper()
        if fmt not in image_convert.FORMATS:
            fmt = "WEBP"
        self._loading = True
        self.fmt_seg.setCurrentItem(fmt)
        self._fmt = fmt
        self.q_slider.setValue(cfg.convert_quality)
        self.q_val.setText(str(cfg.convert_quality))
        self.size_spin.setValue(cfg.convert_max_side)
        self.recursive_sw.setChecked(bool(getattr(cfg, "convert_recursive", True)))
        self.exif_sw.setChecked(bool(getattr(cfg, "convert_keep_exif", False)))
        if cfg.convert_dir:
            self.custom_radio.setChecked(True)
        else:
            self.same_radio.setChecked(True)
        self._loading = False
        self._sync_format()
        self._sync_dir()

    def _save_options(self) -> None:
        if getattr(self, "_loading", False):
            return
        cfg = get_settings()
        cfg.convert_format = self._fmt
        cfg.convert_quality = self.q_slider.value()
        cfg.convert_max_side = self.size_spin.value()
        cfg.convert_dir = self._custom_dir if self.custom_radio.isChecked() else ""
        # 以下两项若 Settings 未声明字段则仅本次运行有效
        cfg.convert_recursive = self.recursive_sw.isChecked()
        cfg.convert_keep_exif = self.exif_sw.isChecked()
        cfg.save()

    def _on_format(self, name: str) -> None:
        self._fmt = name
        self._sync_format()
        self._save_options()

    def _on_quality(self, v: int) -> None:
        self.q_val.setText(str(v))

    def _sync_format(self) -> None:
        lossy = image_convert.is_lossy(self._fmt)
        self.fmt_note.setText(FORMAT_NOTES.get(self._fmt, ""))
        for w in (self.q_slider, self.q_val, self.q_label):
            w.setEnabled(lossy)
        self.q_note.setText("数值越高画质越好、体积越大，推荐 80–90"
                            if lossy else f"{self._fmt} 为无损格式，不使用质量参数")
        exif_ok = self._fmt in image_convert.EXIF_FORMATS
        self.exif_sw.setEnabled(exif_ok)
        self.exif_label.setEnabled(exif_ok)
        self.exif_note.setText("保留拍摄时间、相机等信息，默认去除以保护隐私"
                               if exif_ok else f"{self._fmt} 不支持写入 EXIF")

    def _on_dir_mode(self, *_):
        if self.custom_radio.isChecked() and not self._custom_dir and not self._loading:
            self._pick_out_dir()
        self._sync_dir()
        self._save_options()

    def _sync_dir(self) -> None:
        custom = self.custom_radio.isChecked()
        self.browse_btn.setEnabled(custom)
        if custom and self._custom_dir:
            self.dir_label.setText(os.path.normpath(self._custom_dir))
        elif custom:
            self.dir_label.setText("尚未选择输出目录")
        else:
            self.dir_label.setText("与每张原图保存在同一文件夹")

    def _pick_out_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", self._custom_dir)
        if folder:
            self._custom_dir = folder
            self.custom_radio.setChecked(True)
        elif not self._custom_dir:
            self.same_radio.setChecked(True)
        self._sync_dir()
        self._save_options()

    # ------------------------------------------------------------ 添加文件
    def _pick_files(self) -> None:
        if self._busy():
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择图片", "", INPUT_FILTER)
        if files:
            self._add_paths(files)

    def _pick_dir(self) -> None:
        if self._busy():
            return
        folder = QFileDialog.getExistingDirectory(self, "选择图片文件夹")
        if folder:
            self._add_paths([folder])

    def _add_paths(self, paths: list[str]) -> None:
        if self._busy() or not paths:
            return
        self._collecting = True
        self.chip_changed.emit("读取中", "blue")
        self._cancel.clear()
        self.source_card.setEnabled(False)
        self.run_btn.setEnabled(True)
        self.run_btn.setText("停止读取")
        self.run_btn.setIcon(FIF.PAUSE)
        self.status.setText("正在读取图片列表…")
        recursive = self.recursive_sw.isChecked()
        worker = TaskWorker(lambda: list(image_convert.iter_images(paths, recursive, self._cancel)))
        worker.done.connect(self._start_append)
        worker.failed.connect(self._read_failed)
        worker.finished.connect(lambda: self._workers.remove(worker))
        worker.finished.connect(worker.deleteLater)
        self._workers.append(worker)
        worker.start()

    def _read_failed(self, msg):
        self._finish_add()
        notify(self, "error", "读取失败", msg)

    def _start_append(self, files):
        self._pending = files
        self._next_row = 0
        self._first_added = len(self._files)
        self._append_batch()

    def _append_batch(self):
        # 分帧填充大批量文件，保持停止按钮和窗口事件可响应。
        if self._cancel.is_set():
            self._finish_add()
            return
        stop = min(self._next_row + 100, len(self._pending))
        self.table.setUpdatesEnabled(False)
        try:
            for path, size in self._pending[self._next_row:stop]:
                key = os.path.normcase(path)
                if key in self._index:
                    continue
                index = len(self._files)
                self._index[key] = index
                self._files.append(dict(path=path, size=size, status="wait", detail="", dst=""))
                self._append_row(index)
        finally:
            self.table.setUpdatesEnabled(True)
        self._next_row = stop
        if stop < len(self._pending):
            self.status.setText(f"已读取 {stop:,} / {len(self._pending):,} 张")
            self._add_timer.start(1)
            return
        first = self._first_added
        count = stop
        self._finish_add()
        if first == len(self._files):
            self.status.setText("所选图片已在列表中" if count else "没有可读取的图片，请检查格式和权限")
        else:
            self._load_thumbs([f["path"] for f in self._files[first:128]])

    def _finish_add(self):
        self._pending.clear()
        self.chip_changed.emit("", "gray")
        self._collecting = False
        self.run_btn.setText("开始转换")
        self.run_btn.setIcon(FIF.PLAY)
        self.source_card.setEnabled(True)
        self._refresh_state()
        if self._cancel.is_set():
            self.status.setText(f"已停止读取，列表中有 {len(self._files)} 张图片")

    def shutdown(self):
        self._cancel.set()
        self._thumb_cancel.set()
        self._add_timer.stop()

    def can_release(self):
        return not self._busy() and not self._workers and not self._files

    def _cell_clicked(self, row, column):
        if column == 4 and not self._busy():
            self._remove_rows([row])

    def _open_result(self, row: int, column: int) -> None:
        if column != 4 and 0 <= row < len(self._files) and self._files[row]["dst"]:
            folder = os.path.dirname(self._files[row]["dst"])
            if not os.path.isdir(folder) or not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
                notify(self, "warning", "无法打开输出目录", folder)

    def _append_row(self, i: int) -> None:
        item = self._files[i]
        r = self.table.rowCount()
        self.table.insertRow(r)
        name = QTableWidgetItem(os.path.basename(item["path"]))
        name.setToolTip(os.path.normpath(item["path"]))
        name.setIcon(self._photo_icon)
        self.table.setItem(r, 0, name)
        size = QTableWidgetItem(fmt_size(item["size"]))
        size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.setItem(r, 1, size)
        result = QTableWidgetItem()
        result.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.setItem(r, 2, result)
        self.table.setItem(r, 3, QTableWidgetItem())
        self._paint_status(r)
        remove = QTableWidgetItem("×")
        remove.setTextAlignment(Qt.AlignCenter)
        remove.setToolTip("从列表移除，不删除原图")
        self.table.setItem(r, 4, remove)

    def _load_thumbs(self, paths: list[str]) -> None:
        if not paths:
            return
        w = TaskWorker(load_thumbs, paths, self._thumb_cancel)
        w.done.connect(self._on_thumbs)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.finished.connect(w.deleteLater)
        self._workers.append(w)
        w.start()

    def _on_thumbs(self, pairs) -> None:
        for path, img in pairs:
            idx = self._index.get(os.path.normcase(os.path.abspath(path)))
            if idx is not None and idx < self.table.rowCount():
                icon = square_icon(img)
                self._thumbs[path] = icon
                it = self.table.item(idx, 0)
                if it is not None:
                    it.setIcon(icon)

    # ------------------------------------------------------------ 移除
    def _remove_rows(self, rows: list[int]) -> None:
        for r in sorted(set(rows), reverse=True):
            if 0 <= r < len(self._files):
                self._thumbs.pop(self._files.pop(r)["path"], None)
                self.table.removeRow(r)
        self._reindex()
        self._refresh_state()

    def _reindex(self) -> None:
        self._index = {os.path.normcase(os.path.abspath(f["path"])): i
                       for i, f in enumerate(self._files)}

    def _clear(self) -> None:
        if self._busy():
            return
        self._thumb_cancel.set()
        self._thumb_cancel = threading.Event()
        self._files.clear()
        self._thumbs.clear()
        self._index.clear()
        self.table.setRowCount(0)
        self._refresh_state()

    # ------------------------------------------------------------ 状态显示
    STATUS = {
        "wait": ("等待", "TEXT_FAINT"),
        "run": ("转换中…", "CHART_CPU"),
        "skip": ("已取消", "TEXT_FAINT"),
        "fail": ("失败", "RED"),
        "ok": ("完成", "GREEN"),
    }

    def _paint_status(self, r: int) -> None:
        st_item = self.table.item(r, 3)
        res_item = self.table.item(r, 2)
        if st_item is None or res_item is None or r >= len(self._files):
            return
        item = self._files[r]
        text, key = self.STATUS.get(item["status"], ("", "TEXT_FAINT"))
        st_item.setText(text)
        st_item.setForeground(QColor(theme.color(key)))
        detail = item["detail"] if item["status"] in ("ok", "fail") else ""
        res_item.setText(detail)
        res_item.setForeground(QColor(theme.color("RED" if item["status"] == "fail" else "TEXT")))
        tip = detail
        if item["dst"]:
            tip = f"{detail}\n输出：{os.path.normpath(item['dst'])}"
        st_item.setToolTip(tip)
        res_item.setToolTip(tip)

    def _recolor_status(self, *_):
        for r in range(self.table.rowCount()):
            self._paint_status(r)

    def _refresh_state(self) -> None:
        n = len(self._files)
        has = n > 0
        self.stack.setCurrentIndex(1 if has else 0)
        self.list_hint.setVisible(has)
        self.actions_box.setVisible(has)
        total = sum(f["size"] for f in self._files)
        self.count_pill.set_state(f"{n} 张 · {fmt_size(total)}" if has else "0 张",
                                  "blue" if has else "gray")
        if not self._busy():
            self.run_btn.setEnabled(has)
            self.status.setText(f"已添加 {n} 张图片，准备就绪" if has
                                else "添加图片后即可开始转换")

    # ------------------------------------------------------------ 拖放 / 键盘
    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if not hasattr(self, "table"):
            return super().eventFilter(obj, e)
        if obj is self:
            t = e.type()
            if t in (QEvent.DragEnter, QEvent.DragMove):
                if e.mimeData().hasUrls() and not self._busy():
                    e.acceptProposedAction()
                    self.drop.set_drag_active(True)
                    return True
            elif t == QEvent.DragLeave:
                self.drop.set_drag_active(False)
            elif t == QEvent.Drop:
                self.drop.set_drag_active(False)
                paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
                if paths and not self._busy():
                    e.acceptProposedAction()
                    self._add_paths(paths)
                    return True
        elif obj is self.table and e.type() == QEvent.KeyPress:
            if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and not self._busy():
                rows = [i.row() for i in self.table.selectionModel().selectedRows()]
                if rows:
                    self._remove_rows(rows)
                    return True
        return super().eventFilter(obj, e)

    # ------------------------------------------------------------ 转换
    def _busy(self) -> bool:
        return self._collecting or self._job is not None

    def _run_or_cancel(self) -> None:
        if self._busy():
            self._cancel.set()
            self.run_btn.setEnabled(False)
            self.status.setText("正在停止读取…" if self._collecting else "正在停止，当前图片完成后结束…")
            return
        self._run()

    def _run(self) -> None:
        if not self._files:
            return
        out_dir = ""
        if self.custom_radio.isChecked():
            out_dir = self._custom_dir
            if not out_dir:
                notify(self, "warning", "请选择输出目录", "或改为输出到原图所在目录")
                return
        self._save_options()
        for i, f in enumerate(self._files):
            f.update(status="wait", detail="", dst="")
            self._paint_status(i)

        self._cancel.clear()
        self._live = []
        self._out_dir = out_dir
        paths = [f["path"] for f in self._files]
        params = dict(out_dir=out_dir, fmt=self._fmt,
                      quality=self.q_slider.value(),
                      max_side=self.size_spin.value(),
                      keep_exif=self.exif_sw.isChecked() and self.exif_sw.isEnabled())
        self.progress.setValue(0)
        self.progress.show()
        self.run_btn.setText("停止")
        self.run_btn.setIcon(FIF.PAUSE)
        self.source_card.setEnabled(False)

        self.chip_changed.emit("转换中", "blue")
        self._job = TaskWorker(self._convert_all, paths, params, with_progress=True)
        self._job.progress.connect(self._on_progress)
        self._job.done.connect(self._on_done)
        self._job.failed.connect(lambda msg: self._on_done(None, msg))
        self._job.finished.connect(self._job.deleteLater)
        self._job.start()

    def _convert_all(self, paths: list[str], params: dict, progress) -> list:
        """后台线程：逐张转换，进度通过 ``start:i`` / ``done:i`` 通知界面。"""
        for i, src in enumerate(paths):
            if self._cancel.is_set():
                break
            progress(f"start:{i}")
            self._live.append(image_convert.convert_one(src, **params))
            progress(f"done:{i}")
        return list(self._live)

    def _on_progress(self, msg: str) -> None:
        kind, _, idx = msg.partition(":")
        i = int(idx)
        if i >= len(self._files):
            return
        total = len(self._files)
        item = self._files[i]
        if kind == "start":
            item["status"] = "run"
            self.status.setText(f"正在转换 {i + 1} / {total}：{os.path.basename(item['path'])}")
            self.table.scrollToItem(self.table.item(i, 0))
        else:
            res = self._live[i]
            if res.ok:
                item["status"] = "ok"
                item["dst"] = res.dst
                item["detail"] = fmt_size(res.after)
                if res.before:
                    delta = (res.after - res.before) / res.before * 100
                    item["detail"] += f" · {delta:+.0f}%".replace("-", "−")
            else:
                item["status"] = "fail"
                item["detail"] = res.error or "未知错误"
            self.progress.setValue(int((i + 1) / total * 100))
        self._paint_status(i)

    def _on_done(self, results, err: str = "") -> None:
        if self._job is not None:
            self._job.wait(200)
        self._job = None
        self.chip_changed.emit("", "gray")
        self._live = []
        self.progress.hide()
        self.run_btn.setText("开始转换")
        self.run_btn.setIcon(FIF.PLAY)
        self.source_card.setEnabled(True)
        for i, f in enumerate(self._files):
            if f["status"] in ("wait", "run"):
                f["status"] = "skip"
                self._paint_status(i)
        self._refresh_state()
        if results is None:
            notify(self, "error", "转换出错", err)
            return

        ok = [r for r in results if r.ok]
        fail = [r for r in results if not r.ok]
        skipped = len(self._files) - len(results)
        before = sum(r.before for r in ok)
        after = sum(r.after for r in ok)
        parts = [f"成功 {len(ok)} 张"]
        if fail:
            parts.append(f"失败 {len(fail)} 张")
        if skipped > 0:
            parts.append(f"未处理 {skipped} 张")
        summary = "，".join(parts)
        if ok:
            summary += f" · {fmt_size(before)} → {fmt_size(after)}"
            if before and after < before:
                summary += f"（减少 {(before - after) / before * 100:.0f}%）"
        self.status.setText(summary)

        target = self._out_dir or (os.path.dirname(ok[0].dst) if ok else "")
        title = "转换完成" if not fail and skipped <= 0 else "转换结束"
        factory = InfoBar.success if not fail else InfoBar.warning
        bar = factory(title=title, content=summary, orient=Qt.Vertical,
                      isClosable=True, position=InfoBarPosition.TOP_RIGHT,
                      duration=8000, parent=self.window())
        if target and os.path.isdir(target):
            btn = PushButton("打开输出目录")
            btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(target)))
            bar.addWidget(btn)


class ToolsPage(BasePage):
    """Standalone image converter for callers outside the utility hub."""

    def __init__(self, parent=None):
        super().__init__("toolsPage", "图片转换", parent=parent)
        self.vbox.addWidget(ImageConversionPanel(self.view))
