"""清理页：内存释放（工作集 + 原生内存列表）与磁盘白名单清理。

布局：左列为「内存释放」与「磁盘清理」两张卡片，右列为「磁盘空间」。
耗时操作（内存清理、磁盘扫描与清理）全部放到 ``TaskWorker`` 后台线程。

本模块还提供几个排版小工具（``value_html`` / ``ElidedCaption`` / ``muted``），
优化页也会复用，保证两页的数字与说明文字风格一致。
"""
from __future__ import annotations

import os
import time
from threading import Event

from PySide6.QtCore import Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSizePolicy, QLabel, QFrame, QBoxLayout,
)
from qfluentwidgets import (
    BodyLabel, PlainTextEdit, CaptionLabel, StrongBodyLabel, CheckBox, PrimaryPushButton,
    PushButton, MessageBox, ProgressBar, IndeterminateProgressBar, IndeterminateProgressRing, IconWidget,
    InfoBarIcon, FluentIcon as FIF, TransparentPushButton, qconfig,
)

from core import sys_stats, disk_cleaner, memory_cleaner
from core.config import get_settings
from ui import theme
from ui.common import BasePage, Card, StatusPill, TaskWorker, notify, hline
from ui.widgets import RadialGauge, MiniBar

MUTED_LIGHT = QColor("#6B7280")
MUTED_DARK = QColor("#9AA3B2")


# ================================================================ 排版工具
def muted(label):
    """把 qfluentwidgets 标签设为次要文字色（浅/深色各一套）。"""
    label.setTextColor(MUTED_LIGHT, MUTED_DARK)
    return label


def split_value(text: str) -> tuple[str, str]:
    """'12.3 GB' → ('12.3', 'GB')；没有单位时单位为空。"""
    num, _, unit = text.partition(" ")
    return num, unit


def value_html(text: str, num_px: int = 20, unit_px: int = 12,
               weight: int = 600) -> str:
    """大号数字 + 小号单位（同一行内基线对齐）。text 形如 '12.3 GB' / '62%'。"""
    if text.endswith("%") and " " not in text:
        num, unit, gap = text[:-1], "%", ""
    else:
        num, unit = split_value(text)
        gap = "&#8202;" if unit else ""
    html = f'<span style="font-size:{num_px}px; font-weight:{weight};">{num}</span>'
    if unit:
        html += f'<span style="font-size:{unit_px}px;">{gap}{unit}</span>'
    return html



class _Spinner(IndeterminateProgressRing):
    """小号转圈，保留 start()/stop() 接口，停止时不占用动画。"""

    def __init__(self):
        super().__init__(start=False)
        self.setFixedSize(20, 20)
        self.setStrokeWidth(3)

    def start(self):  # noqa: D401
        self.setVisible(True)
        super().start()

    def stop(self):
        super().stop()

class ValueLabel(BodyLabel):
    """显示「大数字 + 小单位」的富文本标签。"""

    def __init__(self, num_px: int = 20, unit_px: int = 12, weight: int = 600,
                 align=Qt.AlignLeft | Qt.AlignVCenter, parent=None):
        super().__init__(parent)
        self._num_px, self._unit_px, self._weight = num_px, unit_px, weight
        self._raw = None
        self.setTextFormat(Qt.RichText)
        self.setAlignment(align)
        self.set_value("—")

    def set_value(self, text: str) -> None:
        if text == self._raw:
            return
        self._raw = text
        self.setText(value_html(text, self._num_px, self._unit_px, self._weight))


class _ElideMixin:
    """文字过长时末尾显示「…」，完整内容放到悬停提示里；绝不裁切半个字。"""

    def _elide_init(self, text: str) -> None:
        self._full = ""
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self._full = text
        self._apply_elide()
        self.updateGeometry()

    def full_text(self) -> str:
        return self._full

    def _apply_elide(self) -> None:
        fm = self.fontMetrics()
        shown = fm.elidedText(self._full, Qt.ElideRight, max(0, self.width()))
        QLabel.setText(self, shown)
        self.setToolTip(self._full if shown != self._full else "")

    def sizeHint(self) -> QSize:  # noqa: N802
        base = QLabel.sizeHint(self)
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, base.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(24, QLabel.minimumSizeHint(self).height())

    def resizeEvent(self, e) -> None:  # noqa: N802
        QLabel.resizeEvent(self, e)
        self._apply_elide()


class ElidedCaption(_ElideMixin, CaptionLabel):
    def __init__(self, text: str = "", parent=None):
        CaptionLabel.__init__(self, parent)
        self._elide_init(text)


class ElidedBody(_ElideMixin, BodyLabel):
    def __init__(self, text: str = "", parent=None):
        BodyLabel.__init__(self, parent)
        self._elide_init(text)


def fixed_width_for(label, sample: str) -> int:
    """按样例文字估算数字列宽度，让列右对齐且数值变化时不抖动。"""
    return label.fontMetrics().horizontalAdvance(sample) + 4


def icon_box(icon, size: int, top: int) -> QWidget:
    """带顶部留白的小图标，让图标与旁边首行文字垂直居中对齐。"""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, top, 0, 0)
    lay.setSpacing(0)
    iw = IconWidget(icon)
    iw.setFixedSize(size, size)
    lay.addWidget(iw)
    box.setFixedWidth(size)
    return box


def warn_row(text: str) -> QWidget:
    """琥珀色警告图标 + 说明文字（自动换行）。"""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    lay.addWidget(icon_box(InfoBarIcon.WARNING, 14, 2), 0, Qt.AlignTop | Qt.AlignLeft)
    lab = muted(CaptionLabel(text))
    lab.setWordWrap(True)
    lay.addWidget(lab, 1)
    w.label = lab  # type: ignore[attr-defined]
    return w


# ================================================================ 部件
_AREAS = (
    ("clean_working_set", "工作集", False),
    ("clean_standby_list", "待机列表", True),
    ("clean_modified_page", "修改页列表", True),
    ("clean_combined_list", "合并内存列表", True),
    ("clean_system_cache", "系统缓存", True),
)


class _Stat(QWidget):
    """标签在上、数值在下的统计块。"""

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.caption = muted(CaptionLabel(caption))
        self.value = ValueLabel(22, 12)
        lay.addWidget(self.caption)
        lay.addWidget(self.value)


class _TargetRow(QWidget):
    """磁盘清理的一行：勾选 · 名称/说明 · 大小 · 文件数 · 占比条。"""

    def __init__(self, target: disk_cleaner.CleanTarget, size_w: int, count_w: int,
                 bar_w: int, on_toggle, parent=None):
        super().__init__(parent)
        self.target = target
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 8)
        lay.setSpacing(12)

        self.check = CheckBox()
        self.check.setFixedWidth(22)
        self.check.setAccessibleName(target.label)
        self.check.stateChanged.connect(lambda *_: on_toggle())
        lay.addWidget(self.check, 0, Qt.AlignVCenter)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.name = ElidedBody(target.label)
        title_row.addWidget(self.name)
        muted_caption = CaptionLabel(target.category)
        muted_caption.setTextColor(MUTED_LIGHT, MUTED_DARK)
        title_row.addWidget(muted_caption, 0, Qt.AlignVCenter)
        if getattr(target, "risk", "") == "caution":
            title_row.addWidget(StatusPill("需注意", "amber"), 0, Qt.AlignVCenter)
        elif not target.removable:
            title_row.addWidget(StatusPill("仅统计", "gray"), 0, Qt.AlignVCenter)
        elif target.irreversible:
            title_row.addWidget(StatusPill("不可恢复", "red"), 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        texts.addLayout(title_row)
        note = target.description
        if target.min_days and "保留最近" not in note:
            note = f"保留最近 {target.min_days} 天 · {note}"
        self.desc = muted(ElidedCaption(note))
        self.desc.setToolTip(note)
        texts.addWidget(self.desc)
        lay.addLayout(texts, 1)

        self.size = BodyLabel(sys_stats.fmt_bytes(target.size_bytes))
        self.size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.size.setFixedWidth(size_w)
        f = self.size.font()
        f.setWeight(f.Weight.DemiBold)
        self.size.setFont(f)
        lay.addWidget(self.size)

        self.count = muted(CaptionLabel(f"{target.file_count} 项"))
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.count.setFixedWidth(count_w)
        lay.addWidget(self.count)

        self.bar = MiniBar(theme.accent(), show_text=False, height=6)
        self.bar.setFixedWidth(bar_w)
        lay.addWidget(self.bar, 0, Qt.AlignVCenter)

        empty = target.size_bytes <= 0 and target.file_count <= 0
        self.check.setEnabled(not empty and target.removable)
        if target.key != "recycle_bin" and (not empty or target.protected or target.unreadable):
            self.detail_btn = TransparentPushButton("详情")
            self.detail_btn.setAccessibleName(f"查看{target.label}扫描详情")
            title_row.addWidget(self.detail_btn)
            self.detail_btn.clicked.connect(self._details)
        if empty:
            muted(self.size)
            self.setCursor(Qt.ArrowCursor)
            self.setToolTip("没有可清理的内容")

    def _details(self):
        target = self.target
        lines = [f"保留 {target.protected:,} 项 · 无法读取 {target.unreadable:,} 项",
                 "", "扫描位置", *target.paths]
        if target.preview:
            lines.extend(["", "最大的文件（最多 8 项）"])
            lines.extend(f"{sys_stats.fmt_bytes(size)}  {path}" for size, path in target.preview)
        box = MessageBox(target.label, self.desc.full_text(), self.window())
        preview = PlainTextEdit(box.widget)
        preview.setReadOnly(True)
        preview.setPlainText("\n".join(lines))
        preview.setMinimumSize(420, 170)
        box.textLayout.addWidget(preview)
        box.widget.setFixedSize(min(650, max(470, self.window().width() - 96)), 390)
        box.cancelButton.hide()
        box.yesButton.setText("知道了")
        box.exec()
        box.deleteLater()

    def set_ratio(self, ratio: float) -> None:
        self.bar.set_value(ratio * 100, theme.RED if self.target.irreversible
                           else theme.accent())

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.check.isEnabled():
            self.check.setChecked(not self.check.isChecked())
        super().mouseReleaseEvent(e)


class _DiskRow(QWidget):
    """磁盘空间卡片中的一个分区。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.name = StrongBodyLabel("")
        top.addWidget(self.name, 0, Qt.AlignBottom)
        self.tag = StatusPill("系统盘", "gray")
        top.addWidget(self.tag, 0, Qt.AlignVCenter)
        top.addStretch(1)
        self.free_caption = muted(CaptionLabel("可用"))
        top.addWidget(self.free_caption, 0, Qt.AlignBottom)
        self.free = ValueLabel(16, 11, 600, Qt.AlignRight | Qt.AlignBottom)
        top.addWidget(self.free, 0, Qt.AlignBottom)
        lay.addLayout(top)

        self.bar = MiniBar(theme.accent(), show_text=False, height=6)
        lay.addWidget(self.bar)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.used = muted(CaptionLabel(""))
        bottom.addWidget(self.used)
        bottom.addStretch(1)
        self.pct = muted(CaptionLabel(""))
        self.pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bottom.addWidget(self.pct)
        lay.addLayout(bottom)

    def set_disk(self, d, is_system: bool) -> None:
        name = d.device.rstrip("\\/") or d.mount
        self.name.setText(name)
        self.tag.setVisible(is_system)
        self.free.set_value(sys_stats.fmt_bytes(d.free_bytes))
        self.bar.set_value(d.percent, theme.status_color(d.percent)
                           if d.percent >= 85 else theme.accent())
        self.used.setText(f"已用 {sys_stats.fmt_bytes(d.used_bytes)}"
                          f" / 共 {sys_stats.fmt_bytes(d.total_bytes)}")
        self.pct.setText(f"{d.percent:.0f}%")


# ================================================================ 页面
class CleanPage(BasePage):
    def __init__(self, parent=None):
        super().__init__("cleanPage", "清理", "释放内存，清理临时与缓存文件", parent)
        self.cfg = get_settings()
        self._workers: list[TaskWorker] = []
        self._targets: list[disk_cleaner.CleanTarget] = []
        self._rows: list[_TargetRow] = []
        self._check_state: dict[str, bool] = {}
        self._scanned = False
        self._targets_scanned = False
        self._scanning = False
        self._stop_scan = Event()
        self._stop_clean = Event()
        self._closing = False
        self._cleaning = False
        self._disk_rows: list[_DiskRow] = []
        self._is_admin = memory_cleaner.is_admin()

        self.cols = QBoxLayout(QBoxLayout.LeftToRight)
        self.cols.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(16)
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(self._build_memory_card())
        left.addWidget(self._build_disk_card())
        left.addStretch(1)
        self.left_w = QWidget()
        self.left_w.setLayout(left)
        self.left_w.setMinimumWidth(440)
        self.cols.addWidget(self.left_w, 3)

        right = QVBoxLayout()
        right.setSpacing(16)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self._build_space_card())
        right.addWidget(self._build_safety_card())
        right.addStretch(1)
        self.right_w = QWidget()
        self.right_w.setLayout(right)
        self.right_w.setMinimumWidth(300)
        self.right_w.setMaximumWidth(400)
        self.right_w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.cols.addWidget(self.right_w, 0)
        self.vbox.addLayout(self.cols)
        self._wide = True

        self._area_flags = None

    # ------------------------------------------------------------ 自适应
    def _relayout(self, force: bool = False) -> None:
        """窄窗口时右列（磁盘空间 / 安全说明）落到下方，避免内容被裁切。"""
        w = max(self.width(), self.viewport().width()) - 64
        wide = w >= 1000
        if wide == self._wide and not force:
            return
        self._wide = wide
        if wide:
            self.cols.setDirection(QBoxLayout.Direction.LeftToRight)
            self.right_w.setMinimumWidth(300)
            self.right_w.setMaximumWidth(400)
            self.right_w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        else:
            self.cols.setDirection(QBoxLayout.Direction.TopToBottom)
            self.right_w.setMinimumWidth(0)
            self.right_w.setMaximumWidth(16777215)
            self.right_w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.cols.invalidate()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._relayout()

    # ------------------------------------------------------------ 构建
    def _build_memory_card(self) -> Card:
        card = Card("内存释放", "不结束任何进程", icon=FIF.SPEED_HIGH)
        self.mem_pill = StatusPill("—", "gray")
        card.head_right.addWidget(self.mem_pill)

        row = QHBoxLayout()
        row.setSpacing(22)
        self.gauge = RadialGauge("占用", theme.CHART_MEM, 116)
        row.addWidget(self.gauge, 0, Qt.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(12)
        stats = QHBoxLayout()
        stats.setSpacing(28)
        self.st_used = _Stat("已用")
        self.st_avail = _Stat("可用")
        self.st_total = _Stat("总计")
        for s in (self.st_used, self.st_avail, self.st_total):
            s.setMaximumWidth(170)
            stats.addWidget(s, 1)
        stats.addStretch(0)
        info.addLayout(stats)

        areas = QHBoxLayout()
        areas.setSpacing(6)
        areas.addWidget(muted(CaptionLabel("清理范围")))
        areas.addSpacing(4)
        self.area_box = QHBoxLayout()
        self.area_box.setSpacing(6)
        areas.addLayout(self.area_box)
        areas.addStretch(1)
        info.addLayout(areas)
        row.addLayout(info, 1)
        card.body.addLayout(row)

        if not self._is_admin:
            self.admin_warn = warn_row(
                "未以管理员身份运行：只能裁剪进程工作集，待机列表、修改页列表与系统缓存"
                "需要以管理员身份启动后才能清理。"
            )
            card.body.addWidget(self.admin_warn)

        card.body.addWidget(hline())
        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.last_clean = muted(ElidedCaption("尚未清理"))
        foot.addWidget(self.last_clean, 1)
        self.mem_btn = PrimaryPushButton(FIF.BROOM, "一键释放内存")
        self.mem_btn.setMinimumWidth(148)
        self.mem_btn.clicked.connect(self._clean_memory)
        foot.addWidget(self.mem_btn)
        card.body.addLayout(foot)
        return card

    def _build_disk_card(self) -> Card:
        card = Card("磁盘清理", "扫描后选择清理项", icon=FIF.DELETE)
        self.scan_btn = PushButton(FIF.SYNC, "重新扫描")
        self.scan_btn.clicked.connect(self._scan_or_cancel)
        card.head_right.addWidget(self.scan_btn)

        probe = BodyLabel()
        f = probe.font()
        f.setWeight(f.Weight.DemiBold)
        probe.setFont(f)
        self._size_w = fixed_width_for(probe, "1023.9 MB")
        self._count_w = fixed_width_for(CaptionLabel(), "999999 项")
        self._bar_w = 72

        # 表头：全选 + 列名（与下方各列对齐）
        header = QHBoxLayout()
        header.setContentsMargins(4, 0, 4, 0)
        header.setSpacing(12)
        self.master = CheckBox("全选常规项")
        self.master.setToolTip("全选或取消常规项目。不可恢复项须逐一勾选。")
        self.master.setTristate(True)
        self.master.clicked.connect(self._toggle_all)
        header.addWidget(self.master)
        self.safe_btn = TransparentPushButton("只选安全项")
        self.safe_btn.clicked.connect(self._select_safe)
        header.addWidget(self.safe_btn)
        header.addStretch(1)
        for text, w in (("大小", self._size_w), ("文件数", self._count_w),
                        ("占比", self._bar_w)):
            lab = muted(CaptionLabel(text))
            lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter if text != "占比"
                             else Qt.AlignLeft | Qt.AlignVCenter)
            lab.setFixedWidth(w)
            header.addWidget(lab)
        self.header_w = QWidget()
        self.header_w.setLayout(header)
        card.body.addWidget(self.header_w)
        card.body.addWidget(hline())

        # 扫描中占位
        self.loading = QWidget()
        ll = QVBoxLayout(self.loading)
        ll.setContentsMargins(0, 18, 0, 18)
        ll.setSpacing(10)
        spin_row = QHBoxLayout()
        spin_row.setSpacing(10)
        spin_row.addStretch(1)
        self.loading_bar = _Spinner()
        spin_row.addWidget(self.loading_bar)
        self.loading_text = muted(CaptionLabel("正在扫描临时文件与缓存…"))
        spin_row.addWidget(self.loading_text)
        spin_row.addStretch(1)
        ll.addLayout(spin_row)
        card.body.addWidget(self.loading)

        self.rows_w = QWidget()
        self.rows_box = QVBoxLayout(self.rows_w)
        self.rows_box.setContentsMargins(0, 0, 0, 0)
        self.rows_box.setSpacing(0)
        card.body.addWidget(self.rows_w)

        # 清理进度
        self.prog_w = QWidget()
        pl = QVBoxLayout(self.prog_w)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        self.prog_bar = ProgressBar()
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.prog_bar, 1)
        self.stop_btn = PushButton(FIF.CANCEL, "停止清理")
        self.stop_btn.clicked.connect(self._scan_or_cancel)
        progress_row.addWidget(self.stop_btn)
        pl.addLayout(progress_row)
        self.prog_text = muted(ElidedCaption(""))
        pl.addWidget(self.prog_text)
        self.prog_w.hide()
        card.body.addWidget(self.prog_w)

        # 清理结果条（保留到下一次清理，方便回看释放了多少）
        self.result_w = QFrame()
        self.result_w.setObjectName("cleanResult")
        self._result_warning = False
        qconfig.themeChanged.connect(self._style_result)
        rl = QHBoxLayout(self.result_w)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(10)
        self.result_icon = IconWidget(FIF.COMPLETED)
        self.result_icon.setFixedSize(18, 18)
        rl.addWidget(self.result_icon, 0, Qt.AlignVCenter)
        rcol = QVBoxLayout()
        rcol.setSpacing(1)
        self.result_title = StrongBodyLabel("")
        rcol.addWidget(self.result_title)
        self.result_sub = muted(ElidedCaption(""))
        rcol.addWidget(self.result_sub)
        rl.addLayout(rcol, 1)
        self.result_w.hide()
        card.body.addWidget(self.result_w)

        card.body.addWidget(hline())
        foot = QHBoxLayout()
        foot.setSpacing(12)
        sums = QVBoxLayout()
        sums.setSpacing(1)
        self.summary = BodyLabel("")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.RichText)
        sums.addWidget(self.summary)
        self.skip_hint = muted(ElidedCaption("被占用或无权限的文件会自动跳过"))
        sums.addWidget(self.skip_hint)
        foot.addLayout(sums, 1)
        self.clean_btn = PrimaryPushButton(FIF.DELETE, "清理所选")
        self.clean_btn.setMinimumWidth(128)
        self.clean_btn.clicked.connect(self._clean_disk)
        foot.addWidget(self.clean_btn, 0, Qt.AlignVCenter)
        card.body.addLayout(foot)

        self._set_loading(True, "进入页面后自动扫描")
        self.loading_bar.stop()
        self._update_summary()
        return card

    def _build_safety_card(self) -> Card:
        card = Card("安全说明", icon=FIF.INFO)
        card.body.setSpacing(10)
        for text in (
            "「只选安全项」会排除需注意和不可恢复的项目",
            "不碰桌面、文档、下载等个人目录",
            "清理过程不改注册表与系统策略",
            "被占用的文件自动跳过，不强删",
            "只清理扫描时列出的文件，跳过已修改、已移动或被占用的文件",
            "回收站单独确认；旧版 Windows 备份交由系统管理",
        ):
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(icon_box(FIF.ACCEPT, 12, 3), 0, Qt.AlignTop)
            lab = muted(CaptionLabel(text))
            lab.setWordWrap(True)
            row.addWidget(lab, 1)
            card.body.addLayout(row)
        manage = PushButton(FIF.SETTING, "打开 Windows 存储设置")
        manage.clicked.connect(self._open_storage)
        card.body.addWidget(manage)
        return card

    def _open_storage(self):
        if not QDesktopServices.openUrl(QUrl("ms-settings:storagesense")):
            notify(self, "warning", "无法打开存储设置", "请在 Windows 设置中选择「系统 → 存储」")

    def _build_space_card(self) -> Card:
        card = Card("磁盘空间", "实时", icon=FIF.FOLDER)
        self.space_box = QVBoxLayout()
        self.space_box.setSpacing(14)
        card.body.addLayout(self.space_box)
        self.space_empty = muted(CaptionLabel("正在读取分区信息…"))
        self.space_box.addWidget(self.space_empty)
        return card

    # ------------------------------------------------------------ 页面契约
    def set_animated(self, on: bool) -> None:
        self.gauge.set_animated(on)

    def update_data(self, data: dict) -> None:
        mem = data.get("mem")
        if mem is not None:
            self._update_memory(mem)
        disks = data.get("disks")
        if disks is not None and disks is not getattr(self, "_last_disks", None):
            self._last_disks = disks
            self._update_disks(disks)

    def on_external_clean(self, result: dict) -> None:
        self._show_mem_result(result)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._relayout(force=True)
        self.cfg = get_settings()
        flags = tuple(getattr(self.cfg, attr, False) for attr, *_ in _AREAS)
        if self._area_flags != flags:
            self._area_flags = flags
            self._refresh_areas()
        if not self._scanned:
            # 用户快速略过时无需启动大量文件扫描。
            QTimer.singleShot(250, self._scan_if_visible)
        # 复用主采样线程的分区快照，不在界面线程查询可能离线的磁盘。
        latest = getattr(self.window(), "_last_data", None)
        if latest:
            self.update_data(latest)

    def _scan_if_visible(self) -> None:
        if self.isVisible() and not self._scanned:
            self.scan()

    # ------------------------------------------------------------ 内存
    def _update_memory(self, mem) -> None:
        p = mem.percent
        self.gauge.set_color(theme.status_color(p))
        self.gauge.set_value(p, f"{p:.0f}%", "")
        self.mem_pill.set_percent(p)
        self.st_used.value.set_value(sys_stats.fmt_bytes(mem.used_bytes))
        self.st_avail.value.set_value(sys_stats.fmt_bytes(mem.available_bytes))
        self.st_total.value.set_value(sys_stats.fmt_bytes(mem.total_bytes))

    def _refresh_areas(self) -> None:
        while self.area_box.count():
            item = self.area_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        shown = 0
        for attr, name, need_admin in _AREAS:
            if not getattr(self.cfg, attr, False):
                continue
            limited = need_admin and not self._is_admin
            pill = StatusPill(name, "gray" if limited else "blue")
            if limited:
                pill.setToolTip("需要管理员权限")
            self.area_box.addWidget(pill)
            shown += 1
        if not shown:
            self.area_box.addWidget(StatusPill("工作集", "blue"))

    def _clean_memory(self) -> None:
        if any(w.isRunning() for w in self._workers if getattr(w, "_kind", "") == "mem"):
            return
        self.mem_btn.setEnabled(False)
        self.mem_btn.setText("正在释放…")
        w = TaskWorker(memory_cleaner.clean_memory, self.cfg)
        w._kind = "mem"  # type: ignore[attr-defined]
        w.done.connect(self._on_mem_done)
        w.failed.connect(self._on_mem_failed)
        self._start(w)

    def _on_mem_done(self, result: dict) -> None:
        self._reset_mem_btn()
        self._show_mem_result(result)
        text = f"已释放 {sys_stats.fmt_bytes(result.get('freed_bytes', 0))}"
        if not result.get("is_admin"):
            text += "（非管理员，仅裁剪工作集）"
        notify(self, "success", "内存释放完成", text)

    def _on_mem_failed(self, msg: str) -> None:
        self._reset_mem_btn()
        notify(self, "error", "内存释放失败", msg)

    def _reset_mem_btn(self) -> None:
        self.mem_btn.setEnabled(True)
        self.mem_btn.setText("一键释放内存")

    def _show_mem_result(self, result: dict) -> None:
        if not result:
            return
        freed = sys_stats.fmt_bytes(result.get("freed_bytes", 0))
        n = result.get("processed", 0)
        stamp = time.strftime("%H:%M")
        self.last_clean.set_full_text(
            f"上次清理：释放 {freed} · 处理 {n} 个进程 · {stamp}"
        )

    # ------------------------------------------------------------ 磁盘空间
    def _update_disks(self, disks) -> None:
        if len(disks) != len(self._disk_rows):
            for r in self._disk_rows:
                self.space_box.removeWidget(r)
                r.deleteLater()
            self._disk_rows = []
            for _ in disks:
                r = _DiskRow()
                self.space_box.addWidget(r)
                self._disk_rows.append(r)
        self.space_empty.setVisible(not disks)
        if not disks:
            self.space_empty.setText("未检测到分区")
        sysdrive = os.environ.get("SystemDrive", "C:").upper()
        for d, r in zip(disks, self._disk_rows):
            r.set_disk(d, d.mount.upper().startswith(sysdrive))

    # ------------------------------------------------------------ 磁盘清理
    def _start(self, w: TaskWorker) -> None:
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.finished.connect(w.deleteLater)
        w.start()

    def _set_loading(self, on: bool, text: str = "") -> None:
        self.loading.setVisible(on)
        self.rows_w.setVisible(not on)
        if on:
            self.loading_bar.start()
            self.loading_text.setText(text or "正在扫描临时文件与缓存…")
        else:
            self.loading_bar.stop()

    def shutdown(self) -> None:
        self._closing = True
        self._stop_scan.set()
        self._stop_clean.set()

    def _scan_or_cancel(self) -> None:
        if self._cleaning:
            self._stop_clean.set()
            self.stop_btn.setEnabled(False)
            self.scan_btn.setText("正在停止…")
            self.scan_btn.setEnabled(False)
        elif self._scanning:
            self._stop_scan.set()
            self.scan_btn.setText("正在停止…")
            self.scan_btn.setEnabled(False)
        else:
            self.scan()

    def scan(self) -> None:
        if self._busy() or self._closing:
            return
        self._stop_scan.clear()
        self._scanned = True
        self._scanning = True
        self._remember_checks()
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("停止扫描")
        self.scan_btn.setIcon(FIF.CANCEL)
        self._set_loading(True)
        self._update_buttons()
        w = TaskWorker(disk_cleaner.scan, with_progress=True, cancel=self._stop_scan)
        w.progress.connect(lambda label: self.loading_text.setText(f"正在扫描：{label}…"))
        w.done.connect(self._apply_scan)
        w.failed.connect(self._scan_failed)
        self._start(w)

    def _end_scan(self) -> bool:
        self._scanning = False
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("重新扫描")
        self.scan_btn.setIcon(FIF.SYNC)
        self._set_loading(False)
        if self._stop_scan.is_set():
            if not self._closing:
                self._update_summary()
                notify(self, "info", "已停止扫描", "保留上次扫描结果" if self._rows else "可随时重新扫描")
            return False
        return True

    def _scan_failed(self, msg: str) -> None:
        if self._end_scan():
            notify(self, "error", "扫描失败", msg)
            self._update_summary()

    def _remember_checks(self) -> None:
        for r in self._rows:
            if r.check.isEnabled():
                self._check_state[r.target.key] = r.check.isChecked()

    def _apply_scan(self, targets) -> None:
        if not self._end_scan():
            return
        for r in self._rows:
            self.rows_box.removeWidget(r)
            r.deleteLater()
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._rows = []
        self._targets = sorted(targets or [], key=lambda t: (not t.removable, -t.size_bytes))
        protected = sum(t.protected for t in self._targets)
        unreadable = sum(t.unreadable for t in self._targets)
        self.skip_hint.set_full_text(f"保留 {protected:,} 项 · 无法读取 {unreadable:,} 项 · 点击详情查看文件")
        self._targets_scanned = True
        if self.result_w.isVisible():
            QTimer.singleShot(0, self, lambda: self.ensureWidgetVisible(self.result_w))

        max_size = max((t.size_bytes for t in self._targets if t.removable), default=0) or 1
        for i, t in enumerate(self._targets):
            if i:
                self.rows_box.addWidget(hline())
            row = _TargetRow(t, self._size_w, self._count_w, self._bar_w,
                             self._on_check_changed)
            row.set_ratio(t.size_bytes / max_size if t.removable else 0)
            default = self._check_state.get(
                t.key, bool(getattr(self.cfg, f"disk_{t.key}", t.default_on)))
            row.check.blockSignals(True)
            row.check.setChecked(default and row.check.isEnabled())
            row.check.blockSignals(False)
            self.rows_box.addWidget(row)
            self._rows.append(row)
        self._update_summary()

    def _selected(self) -> list[disk_cleaner.CleanTarget]:
        return [r.target for r in self._rows
                if r.check.isChecked() and r.check.isEnabled()]

    def _on_check_changed(self) -> None:
        self._update_summary()

    def _regular_rows(self):
        return [r for r in self._rows if r.check.isEnabled() and not r.target.irreversible]

    def _select_safe(self) -> None:
        for row in self._rows:
            row.check.blockSignals(True)
            row.check.setChecked(row.check.isEnabled() and row.target.risk == disk_cleaner.SAFE)
            row.check.blockSignals(False)
        self._update_summary()

    def _toggle_all(self) -> None:
        enabled = self._regular_rows()
        want = not all(r.check.isChecked() for r in enabled) if enabled else False
        for r in enabled:
            r.check.blockSignals(True)
            r.check.setChecked(want)
            r.check.blockSignals(False)
        self._update_summary()

    def _update_summary(self) -> None:
        sel = self._selected()
        enabled = self._regular_rows()
        n_on = sum(1 for r in enabled if r.check.isChecked())
        state = (Qt.Unchecked if n_on == 0 else
                 Qt.Checked if n_on == len(enabled) else Qt.PartiallyChecked)
        self.master.blockSignals(True)
        self.master.setCheckState(state)
        self.master.blockSignals(False)

        if not self._rows:
            self.summary.setText("没有可清理的项目" if self._targets_scanned else "尚未扫描")
        else:
            size = sys_stats.fmt_bytes(sum(t.size_bytes for t in sel))
            total = sys_stats.fmt_bytes(sum(t.size_bytes for t in self._targets if t.removable))
            self.summary.setText(
                f"已选 <b>{len(sel)}</b> 项，预计释放 <b>{size}</b>"
                f"<span style='font-size:12px;'>　/ 共 {total}</span>"
            )
        self._update_buttons()

    def _busy(self) -> bool:
        return self._scanning or self._cleaning

    def _update_buttons(self) -> None:
        self.master.setEnabled(bool(self._regular_rows()) and not self._busy())
        self.safe_btn.setEnabled(any(r.check.isEnabled() for r in self._rows) and not self._busy())
        self.clean_btn.setEnabled(bool(self._selected()) and not self._busy())

    def _clean_disk(self) -> None:
        selected = self._selected()
        if not selected or self._busy():
            return
        total = sys_stats.fmt_bytes(sum(t.size_bytes for t in selected))
        names = "、".join(t.label for t in selected)
        content = (f"将清理 {len(selected)} 项（{names}），预计释放约 {total}。\n"
                   "被占用或无权限的文件会自动跳过。")
        if any(t.irreversible for t in selected):
            content += ("\n\n注意：已勾选「回收站」：其中的文件将被永久删除，"
                        "无法恢复。")
        caution = [t.label for t in selected if getattr(t, "risk", "") == "caution"]
        if caution:
            content += f"\n\n需注意：{'、'.join(caution)}，可能影响诊断或需重新下载。"
        box = MessageBox("确认清理", content, self.window())
        box.yesButton.setText("开始清理")
        box.cancelButton.setText("取消")
        accepted = box.exec()
        box.deleteLater()
        if not accepted:
            return

        if any(t.key == "recycle_bin" for t in selected):
            confirm = MessageBox("永久清空回收站？", "所有驱动器的回收站将全部清空，操作无法撤销。", self.window())
            confirm.yesButton.setText("永久清空")
            confirm.cancelButton.setText("取消本次清理")
            confirm.cancelButton.setFocus()
            accepted = confirm.exec()
            confirm.deleteLater()
            if not accepted:
                return
        self._cleaning = True
        self._stop_clean.clear()
        self._remember_checks()
        self.scan_btn.setText("停止清理")
        self.scan_btn.setIcon(FIF.CANCEL)
        for r in self._rows:
            r.check.setEnabled(False)
        self.prog_bar.setRange(0, len(selected))
        self.prog_bar.setValue(0)
        self.prog_text.set_full_text("正在准备…")
        self.stop_btn.setEnabled(True)
        self.prog_w.show()
        self._update_buttons()
        QTimer.singleShot(0, self, lambda: self.ensureWidgetVisible(self.prog_w))

        w = TaskWorker(disk_cleaner.clean_targets, selected, with_progress=True, cancel=self._stop_clean)
        w.progress.connect(self._on_clean_progress)
        w.done.connect(self._on_clean_done)
        w.failed.connect(self._on_clean_failed)
        self._start(w)

    def _on_clean_progress(self, msg: str) -> None:
        try:
            i, n, label = msg.split("\t", 2)
            i, n = int(i), int(n)
        except ValueError:
            return
        if label == "完成":
            self.prog_bar.setValue(n)
            self.prog_text.set_full_text("清理完成，正在重新扫描…")
        else:
            self.prog_bar.setValue(i - 1)
            self.prog_text.set_full_text(f"正在清理：{label}（{i} / {n}）")

    def _finish_clean(self) -> None:
        self._cleaning = False
        self._check_state["recycle_bin"] = False
        # 上次预览已经执行，停止复扫时不得继续展示过期结果。
        self._targets_scanned = False
        self._targets.clear()
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._rows.clear()
        self._update_summary()
        self.prog_w.hide()
        self.scan_btn.setEnabled(True)
        self.scan()

    def _style_result(self) -> None:
        color = theme.color("AMBER_SOFT" if self._result_warning else "GREEN_SOFT")
        self.result_w.setStyleSheet(f"#cleanResult {{ background: {color}; border-radius: 8px; }}")

    def _on_clean_done(self, result: dict) -> None:
        freed = sys_stats.fmt_bytes(result.get("freed_bytes", 0))
        removed_n = result.get("removed_files", 0)
        skipped_n = result.get("skipped_files", 0)
        text = f"已释放 {freed}，删除 {removed_n} 项"
        if skipped_n:
            text += f"，跳过 {skipped_n} 项（文件变化、占用或无权限）"
        self.result_title.setText(f"已释放 {freed}")
        sub = f"删除 {removed_n} 项"
        if skipped_n:
            sub += f" · 跳过 {skipped_n} 项（文件变化、占用或无权限）"
        errors = result.get("errors") or []
        if result.get("cancelled"):
            self.result_title.setText(f"已停止 · 已释放 {freed}")
            text = "已停止，" + text
        self._result_warning = bool(errors or skipped_n or result.get("cancelled"))
        details = []
        for item in result.get("items", ()):
            details.append(f"{item['label']} · {sys_stats.fmt_bytes(item['freed_bytes'])}"
                           f" · 删除 {item['removed_files']:,} 项 · 跳过 {item['skipped_files']:,} 项")
        self.result_title.setToolTip("\n".join(details))
        self._style_result()
        self.result_icon.setIcon(FIF.INFO if self._result_warning else FIF.COMPLETED)
        if errors:
            sub += f" · {errors[0]}"
        self.result_sub.set_full_text(sub)
        self.result_w.show()
        notify(self, "warning" if self._result_warning else "success",
               "部分项目未清理" if self._result_warning else "磁盘清理完成", text, duration=4000)
        self._finish_clean()

    def _on_clean_failed(self, msg: str) -> None:
        notify(self, "error", "磁盘清理失败", msg)
        self._finish_clean()
