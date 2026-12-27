"""文件类工具的详细视图：文件校验、批量重命名、目录清单、文件占用、图片处理。"""
from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QRectF, QUrl, QSize
from PySide6.QtGui import QKeySequence, QShortcut, QColor, QFont, QImage, QPainter, QDesktopServices, QBrush
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QGridLayout, QStackedWidget, QSizePolicy,
    QAbstractItemView, QHeaderView, QTableWidgetItem, QTreeWidgetItem, QFileDialog,
    QApplication, QLabel,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, StrongBodyLabel, LineEdit, SpinBox, ComboBox, SwitchButton,
    SegmentedWidget, PushButton, PrimaryPushButton, TransparentPushButton,
    TransparentToolButton, ProgressBar, TableWidget, TreeWidget, MessageBox,
    FluentIcon as FIF, IndicatorPosition, isDarkTheme, qconfig,
)

from core import file_tools
from ui import theme
from ui.common import Card, StatusPill, KeyValueGrid, hline, notify
from ui.widgets.components import ElidedCaptionLabel, ElidedBodyLabel
from ui.tools.base import (
    ToolView, TwoPane, DropArea, DropFilter, StatePanel, caption, copy_text, fmt_size,
    mono_font, tip,
)

IMAGE_FILTER = "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif)"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


def field(label: str, widget: QWidget, hint: str = "") -> QVBoxLayout:
    """「标签 … 控件」一行，可附一行说明。"""
    box = QVBoxLayout()
    box.setSpacing(4)
    row = QHBoxLayout()
    row.setSpacing(10)
    row.addWidget(BodyLabel(label))
    row.addStretch(1)
    row.addWidget(widget)
    box.addLayout(row)
    if hint:
        box.addWidget(caption(hint))
    return box


def switch(checked: bool = False) -> SwitchButton:
    sw = SwitchButton("关", None, IndicatorPosition.RIGHT)
    sw.setOnText("开")
    sw.setOffText("关")
    sw.setChecked(checked)
    return sw


def make_table(headers, min_height=300) -> TableWidget:
    t = TableWidget()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setBorderVisible(True)
    t.setBorderRadius(8)
    t.setWordWrap(False)
    t.setTextElideMode(Qt.ElideMiddle)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().setDefaultSectionSize(40)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.setMinimumHeight(min_height)
    return t


# ================================================================ 文件校验
class HashView(ToolView):
    ALGOS = (("SHA-256", "sha256"), ("SHA-1", "sha1"), ("MD5", "md5"), ("SHA-512", "sha512"))
    LENGTHS = {64: "sha256", 40: "sha1", 32: "md5", 128: "sha512"}

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self._algo = "sha256"
        self._value = ""
        self._cancel = threading.Event()
        self._pending = False
        self._closing = False

        side = Card("选择文件", icon=FIF.DOCUMENT)
        self.drop = DropArea("file", hint="支持任意类型与大小的文件")
        self.drop.picked.connect(lambda _p: self.compute())
        side.body.addWidget(self.drop)
        side.body.addWidget(BodyLabel("算法"))
        self.seg = SegmentedWidget()
        for text, key in self.ALGOS:
            self.seg.addItem(key, text, onClick=lambda _checked=False, k=key: self._set_algo(k))
        self.seg.setCurrentItem("sha256")
        side.body.addWidget(self.seg)
        side.body.addWidget(BodyLabel("预期校验值（可选）"))
        exp_row = QHBoxLayout()
        exp_row.setSpacing(6)
        self.expected = LineEdit()
        self.expected.setPlaceholderText("粘贴发布页提供的校验值")
        self.expected.setClearButtonEnabled(True)
        self.expected.textChanged.connect(self._on_expected)
        exp_row.addWidget(self.expected, 1)
        paste = TransparentToolButton(FIF.PASTE)
        tip(paste, "从剪贴板粘贴")
        paste.clicked.connect(lambda: self.expected.setText(QApplication.clipboard().text().strip()))
        exp_row.addWidget(paste)
        side.body.addLayout(exp_row)
        side.body.addWidget(caption("按长度自动识别算法；大小写与空格不影响比对"))
        self.progress = ProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        side.body.addWidget(self.progress)
        self.run_btn = PrimaryPushButton(FIF.FINGERPRINT, "计算校验值")
        self.run_btn.setMinimumHeight(34)
        self.run_btn.clicked.connect(self.compute)
        side.body.addWidget(self.run_btn)
        self.stop_btn = PushButton(FIF.CANCEL, "停止计算")
        self.stop_btn.clicked.connect(self._stop_hash)
        self.stop_btn.hide()
        side.body.addWidget(self.stop_btn)

        main = Card("校验结果", icon=FIF.CERTIFICATE)
        self.pill = StatusPill("未比对", "gray")
        main.head_right.addWidget(self.pill)
        self.stack = QStackedWidget()
        self.empty = StatePanel(min_height=260)
        self.empty.show_state(FIF.FINGERPRINT, "尚未选择文件", "把文件拖到左侧，或点击选择；选择后会自动计算")
        self.stack.addWidget(self.empty)
        res = QWidget()
        rl = QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(12)
        self.algo_label = CaptionLabel("SHA-256")
        self.algo_label.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        rl.addWidget(self.algo_label)
        self.value_label = QLabel()
        self.value_label.setFont(mono_font(18, QFont.Weight.DemiBold))
        self.value_label.setWordWrap(True)
        self.value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.value_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        rl.addWidget(self.value_label)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.copy_btn = PushButton(FIF.COPY, "复制")
        self.copy_btn.clicked.connect(lambda: copy_text(self, self._value, "校验值"))
        self.copy_up_btn = TransparentPushButton("复制为大写")
        self.copy_up_btn.clicked.connect(lambda: copy_text(self, self._value.upper(), "校验值"))
        btns.addWidget(self.copy_btn)
        btns.addWidget(self.copy_up_btn)
        btns.addStretch(1)
        rl.addLayout(btns)
        self.match_text = caption("")
        rl.addWidget(self.match_text)
        rl.addWidget(hline())
        self.meta = KeyValueGrid(["文件", "大小", "用时"])
        rl.addWidget(self.meta)
        rl.addStretch(1)
        self.stack.addWidget(res)
        main.body.addWidget(self.stack)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=360))
        qconfig.themeChanged.connect(self._paint_value)

    def _set_algo(self, key: str) -> None:
        if key != self._algo:
            self._algo = key
            if self.drop.path():
                self.compute()

    def _norm_expected(self) -> str:
        text = self.expected.text().strip()
        if not text:
            return ""
        # 兼容 sha256sum 文本里的文件名，拒绝静默删掉无效字符后匹配。
        compact = "".join(text.split()).lower()
        first = text.split()[0].lower()
        if len(first) in self.LENGTHS and text[len(first):].startswith(("  ", " *")):
            return first
        return compact

    def _on_expected(self, _t="") -> None:
        exp = self._norm_expected()
        algo = self.LENGTHS.get(len(exp))
        if algo and algo != self._algo and re.fullmatch(r"[0-9a-f]+", exp):
            self.seg.setCurrentItem(algo)
            self._set_algo(algo)
            return
        self._compare()

    def _compare(self) -> None:
        exp = self._norm_expected()
        if not self._value:
            self.pill.set_state("未比对", "gray")
            self.match_text.setText("")
        elif not exp:
            self.pill.set_state("未比对", "gray")
            self.match_text.setText("在左侧粘贴预期校验值即可自动比对")
        elif len(exp) != len(self._value) or not re.fullmatch(r"[0-9a-f]+", exp):
            self.pill.set_state("格式有误", "amber")
            self.match_text.setText(f"请输入 {len(self._value)} 位十六进制校验值")
        elif exp == self._value:
            self.pill.set_state("✓ 一致", "green")
            self.match_text.setText("文件完整，与预期校验值完全一致")
        else:
            self.pill.set_state("✗ 不一致", "red")
            self.match_text.setText("校验值不同，请核对文件、算法和预期值")
        self._paint_value()

    def _paint_value(self, *_):
        exp = self._norm_expected()
        key = "TEXT"
        if self._value and exp:
            key = "GREEN" if exp == self._value else "RED"
        groups = " ".join(self._value[i:i + 8] for i in range(0, len(self._value), 8))
        self.value_label.setText(groups)
        self.value_label.setStyleSheet(f"color: {theme.color(key)}; background: transparent;")

    def can_release(self):
        return not self.expected.text() and not self.drop.path()

    def _stop_hash(self):
        self._pending = False
        self._cancel.set()
        self.stop_btn.setEnabled(False)

    def compute(self) -> None:
        if self._tasks:
            # 文件或算法变更时只保留最新一次请求。
            self._pending = True
            self._cancel.set()
            return
        self._value = ""
        self._compare()
        self.stack.setCurrentIndex(0)
        path = self.drop.path()
        if not path or not os.path.isfile(path):
            self.empty.show_state(FIF.FINGERPRINT, "请选择可读取的文件", "拖入文件或点击选择")
            return
        algo = self._algo
        try:
            st = os.stat(path)
        except OSError as exc:
            self.empty.show_state(FIF.INFO, "无法读取文件", str(exc), "重试", self.compute)
            return
        self.empty.show_state(None, "正在计算校验值…", os.path.basename(path), loading=True)
        self._cancel.clear()
        self.progress.setValue(0)
        self.progress.setVisible(st.st_size > 32 * 1024 * 1024)
        self.stop_btn.setEnabled(True)
        self.stop_btn.show()
        started = time.monotonic()

        def job(progress):
            value = file_tools.hash_file(path, algo, progress=lambda pct: progress(str(pct)),
                                         cancel=self._cancel)
            end = os.stat(path)
            if (end.st_size, end.st_mtime_ns, end.st_ino) != (st.st_size, st.st_mtime_ns, st.st_ino):
                raise RuntimeError("计算期间文件已变更，请重试。")
            return value

        def done(value):
            if not self._cancel.is_set():
                self._show(path, algo, value, time.monotonic() - started, st.st_size)

        def failed(msg):
            self.progress.hide()
            if not self._cancel.is_set():
                self.empty.show_state(FIF.INFO, "计算失败", msg, "重试", self.compute)

        def finished():
            self.stop_btn.hide()
            self.progress.hide()
            if self._cancel.is_set() and not self._pending:
                self.empty.show_state(FIF.INFO, "已停止计算", os.path.basename(path), "重新计算", self.compute)
            if self._pending and not self._closing:
                self._pending = False
                self.compute()

        self.run(job, done, self.run_btn, "计算中…", progress=lambda v: self.progress.setValue(int(v)),
                 on_error=failed, on_finished=finished)

    def _show(self, path, algo, value, elapsed, size) -> None:
        self.progress.hide()
        self._value = value
        self.algo_label.setText(dict((k, t) for t, k in self.ALGOS)[algo])
        self.meta.set("文件", os.path.basename(path))
        self.meta.set("大小", fmt_size(size))
        self.meta.set("用时", f"{elapsed:.1f} 秒" if elapsed >= 0.1 else "< 0.1 秒")
        self.stack.setCurrentIndex(1)
        self._compare()

    def shutdown(self) -> None:
        self._closing = True
        self._cancel.set()


# ================================================================ 批量重命名
class RenameView(ToolView):
    STATUS = {
        "same": ("不变", "TEXT_FAINT"),
        "ok": ("", "PRIMARY"),
        "invalid": ("名称无效", "RED"),
        "duplicate": ("名称重复", "RED"),
        "exists": ("已存在", "RED"),
    }

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.paths: list[str] = []
        self.rows: list[dict] = []
        self.undo_plan: list[tuple[str, str]] = []
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(120)
        self._debounce.timeout.connect(self.refresh)

        side = Card("命名规则", icon=FIF.EDIT, spacing=10)
        self.search = self._line(side, "查找", "要替换的文字，可留空")
        self.replace = self._line(side, "替换为", "可留空，即删除查找到的文字")
        self.prefix = self._line(side, "前缀", "例如 {date}_ 会插入今天日期")
        self.suffix = self._line(side, "后缀", "加在原文件名之后、扩展名之前")
        side.body.addWidget(hline())
        self.numbered = switch(False)
        self.numbered.checkedChanged.connect(self._numbering_changed)
        side.body.addLayout(field("添加序号", self.numbered, "按列表顺序编号，例如 _001"))
        nums = QHBoxLayout()
        nums.setSpacing(10)
        self.start = SpinBox()
        self.start.setRange(0, 999999)
        self.start.setValue(1)
        self.digits = SpinBox()
        self.digits.setRange(1, 6)
        self.digits.setValue(3)
        for lab, w in (("起始", self.start), ("位数", self.digits)):
            nums.addWidget(caption(lab, wrap=False))
            nums.addWidget(w, 1)
            w.valueChanged.connect(lambda _v: self._debounce.start())
        side.body.addLayout(nums)
        self._numbering_changed(False)

        main = Card("预览", icon=FIF.VIEW)
        self.count_pill = StatusPill("0 个文件", "gray")
        main.head.insertWidget(main.head.indexOf(main.hint_label) + 1, self.count_pill)
        self.add_btn = PushButton(FIF.ADD, "添加文件")
        self.add_btn.clicked.connect(self._choose)
        self.clear_btn = TransparentPushButton(FIF.DELETE, "清空")
        self.clear_btn.clicked.connect(self._clear)
        main.head_right.addWidget(self.add_btn)
        main.head_right.addWidget(self.clear_btn)
        self.stack = QStackedWidget()
        self.drop = DropArea("files", "拖入要重命名的文件", "可一次拖入多个文件；文件夹不会被重命名")
        self.drop.setMinimumHeight(300)
        self.drop.picked.connect(self.add_paths)
        self.stack.addWidget(self.drop)
        self.table = make_table(["原文件名", "新文件名"], 320)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        QShortcut(QKeySequence.Delete, self.table, self._remove_selected, context=Qt.WidgetShortcut)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.stack.addWidget(self.table)
        main.body.addWidget(self.stack)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.summary = ElidedCaptionLabel("")
        self.summary.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        foot.addWidget(self.summary, 1)
        self.undo_btn = TransparentPushButton(FIF.RETURN, "撤销上次重命名")
        self.undo_btn.clicked.connect(self.undo)
        self.undo_btn.hide()
        foot.addWidget(self.undo_btn)
        self.apply_btn = PrimaryPushButton(FIF.ACCEPT, "重命名")
        self.apply_btn.setMinimumHeight(34)
        self.apply_btn.clicked.connect(self.apply)
        foot.addWidget(self.apply_btn)
        main.body.addLayout(foot)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=330))
        DropFilter(self, self.add_paths, lambda ps: any(os.path.isfile(p) for p in ps))
        qconfig.themeChanged.connect(self._paint)
        self.refresh()

    def _line(self, card, label, placeholder) -> LineEdit:
        card.body.addWidget(BodyLabel(label))
        e = LineEdit()
        e.setPlaceholderText(placeholder)
        e.setClearButtonEnabled(True)
        e.textChanged.connect(lambda _t: self._debounce.start())
        card.body.addWidget(e)
        return e

    def _numbering_changed(self, on) -> None:
        self.start.setEnabled(on)
        self.digits.setEnabled(on)
        self._debounce.start()

    def _choose(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "选择文件")
        self.add_paths([os.path.normpath(f) for f in files])

    def add_paths(self, paths) -> None:
        known = {os.path.normcase(p) for p in self.paths}
        for p in paths:
            if os.path.isfile(p) and os.path.normcase(p) not in known:
                known.add(os.path.normcase(p))
                self.paths.append(p)
        self.refresh()

    def _clear(self) -> None:
        self.paths = []
        self.refresh()

    def _remove_selected(self):
        if self._tasks:
            return
        rows = {item.row() for item in self.table.selectionModel().selectedRows()}
        if rows:
            self.paths = [path for i, path in enumerate(self.paths) if i not in rows]
            self.table.clearSelection()
            self.refresh()

    def can_release(self):
        return not (self.undo_plan or self.paths or self._debounce.isActive()
                    or any(edit.text() for edit in (self.search, self.replace, self.prefix, self.suffix)))

    def _options(self) -> dict:
        prefix = self.prefix.text().replace("{date}", datetime.now().strftime("%Y-%m-%d"))
        suffix = self.suffix.text().replace("{date}", datetime.now().strftime("%Y-%m-%d"))
        return dict(search=self.search.text(), replacement=self.replace.text(), prefix=prefix,
                    suffix=suffix, start=self.start.value(), numbered=self.numbered.isChecked(),
                    digits=self.digits.value())

    def refresh(self) -> None:
        self.rows = file_tools.rename_preview(self.paths, **self._options()) if self.paths else []
        has = bool(self.paths)
        self.stack.setCurrentIndex(1 if has else 0)
        self.add_btn.setVisible(has)
        self.clear_btn.setVisible(has)
        self.table.setRowCount(len(self.rows))
        self.table.setUpdatesEnabled(False)
        try:
            for i, r in enumerate(self.rows):
                if self.table.item(i, 0) is None:
                    self.table.setItem(i, 0, QTableWidgetItem())
                    self.table.setItem(i, 1, QTableWidgetItem())
                a = self.table.item(i, 0)
                if a.toolTip() != r["source"]:
                    a.setText(os.path.basename(r["source"]))
                    a.setToolTip(r["source"])
                self.table.item(i, 1).setText(r["name"])
            self._paint()
        finally:
            self.table.setUpdatesEnabled(True)
        changed = sum(r["status"] == "ok" for r in self.rows)
        conflicts = sum(r["status"] in ("invalid", "duplicate", "exists") for r in self.rows)
        self.count_pill.set_state(f"{len(self.rows)} 个文件", "blue" if has else "gray")
        if not has:
            self.summary.setText("添加文件后可预览新名称")
        elif conflicts:
            self.summary.setText(f"有 {conflicts} 个冲突（红色标记，悬停查看原因），请调整规则")
        else:
            self.summary.setText(f"将修改 {changed} 个，{len(self.rows) - changed} 个保持不变 · Delete 移出列表")
        self.apply_btn.setText(f"重命名 {changed} 个文件" if changed else "重命名")
        self.apply_btn.setEnabled(bool(changed) and not conflicts and not self.busy())

    def _paint(self, *_):
        for i, r in enumerate(self.rows):
            label, key = self.STATUS[r["status"]]
            a, b = self.table.item(i, 0), self.table.item(i, 1)
            if a is None or b is None:
                continue
            bad = key == "RED"
            color = QColor(theme.accent() if key == "PRIMARY" else theme.color(key))
            b.setForeground(color)
            b.setToolTip(f"{label}：{r['reason']}" if bad else (r["target"] if r["status"] == "ok" else "名称不变"))
            bg = QBrush(QColor(theme.RED_SOFT)) if bad else QBrush()
            a.setBackground(bg)
            b.setBackground(bg)
            if bad:
                b.setText(f"{r['name']}  ·  {label}")

    def apply(self) -> None:
        opts = self._options()
        try:
            plan = [(a, b) for a, b in file_tools.rename_plan(self.paths, **opts) if a != b]
        except (ValueError, OSError) as exc:
            notify(self, "warning", "无法重命名", str(exc))
            return
        if not plan:
            return
        sample = "\n".join(f"{os.path.basename(a)}  →  {os.path.basename(b)}" for a, b in plan[:3])
        more = f"\n…以及另外 {len(plan) - 3} 个" if len(plan) > 3 else ""
        box = MessageBox(f"重命名 {len(plan)} 个文件？", f"{sample}{more}\n\n完成后可以点击「撤销上次重命名」恢复。",
                         self.window())
        box.yesButton.setText("重命名")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        self._execute(plan, undo=False)

    def undo(self) -> None:
        if not self.undo_plan:
            return
        box = MessageBox("撤销上次重命名？", f"将把 {len(self.undo_plan)} 个文件恢复为原来的名称。", self.window())
        box.yesButton.setText("撤销")
        box.cancelButton.setText("取消")
        if box.exec():
            self._execute(self.undo_plan, undo=True)

    def _execute(self, plan, undo: bool) -> None:
        if self._tasks:
            return
        self.setEnabled(False)
        mapping = {os.path.normcase(a): b for a, b in plan}

        def done(count):
            self.paths = [mapping.get(os.path.normcase(p), p) for p in self.paths]
            self.undo_plan = [] if undo else [(b, a) for a, b in plan]
            self.undo_btn.setVisible(bool(self.undo_plan))
            notify(self, "success", "已撤销" if undo else "重命名完成",
                   f"{'已恢复' if undo else '已重命名'} {count} 个文件")

        def failed(msg):
            notify(self, "error", "重命名失败", f"{msg}\n已尽量恢复原文件名")

        def finished():
            self.setEnabled(True)
            self.refresh()
        self.run(lambda: file_tools.apply_rename(plan), done, self.apply_btn, "正在重命名…",
                 on_error=failed, on_finished=finished)


# ================================================================ 目录清单
class ListingView(ToolView):
    PREVIEW_LIMIT = 4000

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.data = None
        self._cancel = threading.Event()

        side = Card("文件夹", icon=FIF.FOLDER, spacing=10)
        self.drop = DropArea("dir", hint="拖入一个文件夹；不会跟随快捷方式与符号链接")
        self.drop.picked.connect(lambda _p: self.generate())
        side.body.addWidget(self.drop)
        self.recursive = switch(True)
        self.recursive.checkedChanged.connect(lambda _on: self.drop.path() and self.generate())
        side.body.addLayout(field("包含子文件夹", self.recursive))
        self.sizes = switch(False)
        side.body.addLayout(field("导出时附带文件大小", self.sizes))
        side.body.addWidget(BodyLabel("文本样式"))
        self.style_seg = SegmentedWidget()
        self.style_seg.addItem("lines", "树形线条")
        self.style_seg.addItem("indent", "缩进")
        self.style_seg.setCurrentItem("lines")
        side.body.addWidget(self.style_seg)
        self.run_btn = PrimaryPushButton(FIF.SYNC, "生成清单")
        self.run_btn.setMinimumHeight(34)
        self.run_btn.clicked.connect(self.generate)
        side.body.addSpacing(4)
        side.body.addWidget(self.run_btn)

        self.stop_btn = PushButton(FIF.CANCEL, "停止读取")
        self.stop_btn.clicked.connect(self._cancel.set)
        self.stop_btn.hide()
        side.body.addWidget(self.stop_btn)
        main = Card("目录树预览", icon=FIF.DOCUMENT)
        self.pill = StatusPill("未生成", "gray")
        main.head.insertWidget(main.head.indexOf(main.hint_label) + 1, self.pill)
        self.copy_btn = PushButton(FIF.COPY, "复制文本")
        self.copy_btn.clicked.connect(self._copy_tree)
        self.save_btn = PushButton(FIF.SAVE, "导出…")
        self.save_btn.clicked.connect(self.export)
        main.head_right.addWidget(self.copy_btn)
        main.head_right.addWidget(self.save_btn)
        self.stack = QStackedWidget()
        self.state = StatePanel(min_height=360)
        self.state.show_state(FIF.FOLDER, "尚未选择文件夹", "选择文件夹后会自动生成目录树")
        self.stack.addWidget(self.state)
        self.tree = TreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["名称", "大小"])
        self.tree.setUniformRowHeights(True)
        self.tree.setMinimumHeight(380)
        hh = self.tree.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        self.tree.setColumnWidth(1, 96)
        self.tree.headerItem().setTextAlignment(0, Qt.AlignLeft | Qt.AlignVCenter)
        self.tree.headerItem().setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        self.stack.addWidget(self.tree)
        main.body.addWidget(self.stack)
        self.note = caption("")
        main.body.addWidget(self.note)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=330))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has = self.data is not None
        self.copy_btn.setEnabled(has)
        self.save_btn.setEnabled(has)

    def generate(self) -> None:
        if self._tasks:
            return
        self.data = None
        self._sync_buttons()
        self.note.clear()
        self.tree.clear()
        self.stack.setCurrentIndex(0)
        root = self.drop.path()
        if not root or not os.path.isdir(root):
            self.pill.set_state("未生成", "gray")
            self.state.show_state(FIF.FOLDER, "请选择可读取的文件夹", "拖入文件夹或点击选择")
            return
        self.drop.setEnabled(False)
        self.recursive.setEnabled(False)
        self._cancel.clear()
        recursive = self.recursive.isChecked()
        self.stack.setCurrentIndex(0)
        self.state.show_state(None, "正在读取目录…", root, loading=True)
        self.pill.set_state("读取中", "blue")
        self.stop_btn.show()

        def failed(msg):
            if self._cancel.is_set():
                self.pill.set_state("已停止", "gray")
                self.state.show_state(FIF.FOLDER, "已停止读取", root, "重新生成", self.generate)
                return
            self.state.show_state(FIF.INFO, "读取失败", msg, "重试", self.generate)
            self.pill.set_state("失败", "red")
        def finished():
            self.drop.setEnabled(True)
            self.recursive.setEnabled(True)
            self.stop_btn.hide()
        self.run(lambda: file_tools.directory_tree(root, recursive, cancel=self._cancel), self._show,
                 self.run_btn, "读取中…", on_error=failed, on_finished=finished)

    def _show(self, data) -> None:
        self.data = data
        self._sync_buttons()
        self.tree.clear()
        budget = [self.PREVIEW_LIMIT]
        folder_icon, file_icon = FIF.FOLDER.icon(), FIF.DOCUMENT.icon()

        def add(parent, node):
            for child in node.get("children", []):
                if budget[0] <= 0:
                    return
                budget[0] -= 1
                item = QTreeWidgetItem(parent, [child["name"], "" if child["dir"] else fmt_size(child["size"])])
                item.setIcon(0, folder_icon if child["dir"] else file_icon)
                item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                item.setToolTip(0, child["name"])
                if child["dir"]:
                    if child.get("size"):
                        item.setText(1, fmt_size(child["size"]))
                    add(item, child)

        root_item = QTreeWidgetItem(self.tree, [data["tree"]["name"], fmt_size(data["size"])])
        root_item.setIcon(0, FIF.FOLDER.icon())
        root_item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        add(root_item, data["tree"])
        root_item.setExpanded(True)
        for i in range(min(root_item.childCount(), 12)):
            root_item.child(i).setExpanded(False)
        self.stack.setCurrentIndex(1)
        self.pill.set_state(f"{data['dirs']:,} 个文件夹 · {data['files']:,} 个文件 · {fmt_size(data['size'])}", "blue")
        notes = []
        shown = self.PREVIEW_LIMIT - budget[0]
        total = data["dirs"] + data["files"]
        if total > shown:
            notes.append(f"预览仅显示前 {shown:,} 项，复制和导出包含全部 {total:,} 项")
        if data["truncated"]:
            notes.append("条目过多，清单已在 100,000 项处截断")
        if data["skipped"]:
            notes.append(f"{data['skipped']} 项因权限不足被跳过")
        self.note.setText("；".join(notes) or "双击文件夹可展开或折叠")

    def can_release(self):
        return not self.drop.path()

    def _tree_options(self):
        return self.data["tree"], self.style_seg.currentRouteKey() or "lines", self.sizes.isChecked()

    def _copy_tree(self):
        if self.data is not None:
            self.run(file_tools.tree_text, lambda text: copy_text(self, text, "目录清单"),
                     self.copy_btn, "生成中…", args=self._tree_options(), on_finished=self._sync_buttons)

    def export(self) -> None:
        if self.data is None:
            return
        name = f"{self.data['tree']['name'] or 'directory'}-清单.txt"
        path, _ = QFileDialog.getSaveFileName(self, "导出清单", name, "文本文件 (*.txt)")
        if not path:
            return
        options = self._tree_options()

        def write():
            text = file_tools.tree_text(*options)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

        self.run(write, lambda _: notify(self, "success", "已导出", os.path.normpath(path)),
                 self.save_btn, "导出中…", on_finished=self._sync_buttons)

    def on_leave(self) -> None:
        # 大目录的树与数据不常驻内存；回来时按原选项重新生成
        if self.data is not None and self.data["dirs"] + self.data["files"] > 2000:
            self.tree.clear()
            self.data = None
            self._sync_buttons()
            self._stale = True

    def on_enter(self) -> None:
        if getattr(self, "_stale", False) and self.drop.path():
            self._stale = False
            self.generate()

    def shutdown(self) -> None:
        self._cancel.set()


# ================================================================ 文件占用
class OwnersView(ToolView):
    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        side = Card("被占用的文件", icon=FIF.DOCUMENT, spacing=10)
        self.drop = DropArea("file", hint="例如无法删除、移动或重命名的文件")
        self.drop.picked.connect(lambda _p: self.query())
        side.body.addWidget(self.drop)
        self.run_btn = PrimaryPushButton(FIF.SEARCH, "查询占用")
        self.run_btn.setMinimumHeight(34)
        self.run_btn.clicked.connect(self.query)
        side.body.addWidget(self.run_btn)
        side.body.addWidget(caption("双击进程或点击右侧链接，可在「进程管理」中查看。"))
        side.body.addWidget(caption("通过 Windows 重启管理器查询。只读查询，不会强制解锁或结束进程；"
                                    "驱动或内核占用可能无法列出。"))

        main = Card("占用进程", icon=FIF.APPLICATION)
        self.pill = StatusPill("未查询", "gray")
        main.head.insertWidget(main.head.indexOf(main.hint_label) + 1, self.pill)
        self.refresh_btn = PushButton(FIF.SYNC, "重新查询")
        self.refresh_btn.clicked.connect(self.query)
        self.refresh_btn.setEnabled(False)
        main.head_right.addWidget(self.refresh_btn)
        self.stack = QStackedWidget()
        self.state = StatePanel(min_height=300)
        self.state.show_state(FIF.SEARCH, "尚未选择文件", "选择文件后会自动查询正在使用它的程序")
        self.stack.addWidget(self.state)
        self.table = make_table(["程序", "PID", "类型", ""], 300)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, w in ((1, 72), (2, 112), (3, 56)):
            hh.setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, w)
        self.table.horizontalHeaderItem(1).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.cellActivated.connect(
            lambda r, _c: self._goto_process(self.table.item(r, 1).text()) if self.table.item(r, 1) else None)
        self.table.cellDoubleClicked.connect(self._open_owner)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.stack.addWidget(self.table)
        main.body.addWidget(self.stack)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=330))

    def can_release(self):
        return not self.drop.path()

    def _open_owner(self, row, column):
        if column != 3 and self.table.item(row, 1):
            self._goto_process(self.table.item(row, 1).text())

    def query(self) -> None:
        path = self.drop.path()
        if self._tasks:
            return
        if not path or not os.path.isfile(path):
            self.stack.setCurrentIndex(0)
            self.pill.set_state("未查询", "gray")
            self.state.show_state(FIF.DOCUMENT, "请选择可读取的文件", "原路径可能已失效，请重新选择")
            return
        from core import windows_tools
        self.drop.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.stack.setCurrentIndex(0)
        self.state.show_state(None, "正在查询…", os.path.basename(path), loading=True)
        self.pill.set_state("查询中", "blue")

        def failed(msg):
            self.pill.set_state("失败", "red")
            self.state.show_state(FIF.INFO, "查询失败", msg, "重试", self.query)
        def finished():
            self.drop.setEnabled(True)
            self.refresh_btn.setEnabled(True)
        self.run(lambda: windows_tools.file_owners(path), self.show_rows, self.run_btn, "查询中…",
                 on_error=failed, on_finished=finished)

    def show_rows(self, rows) -> None:
        self.refresh_btn.setEnabled(True)
        if not rows:
            self.pill.set_state("未被占用", "green")
            self.stack.setCurrentIndex(0)
            self.state.show_state(FIF.ACCEPT, "未发现占用进程",
                                  "没有可识别的程序正在使用此文件。若仍无法操作，可能是权限或驱动层占用。")
            return
        self.pill.set_state(f"{len(rows)} 个进程", "amber")
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            pid, name, service = row[0], row[1], row[2]
            kind = row[3] if len(row) > 3 else "—"
            label = name or "未知程序"
            if service and service != "—":
                label += f"  ·  服务 {service}"
            items = [QTableWidgetItem(label), QTableWidgetItem(str(pid)), QTableWidgetItem(kind)]
            items[0].setIcon(FIF.APPLICATION.icon())
            items[1].setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for j, it in enumerate(items):
                it.setToolTip(it.text())
                self.table.setItem(i, j, it)
            btn = TransparentToolButton(FIF.LINK)
            btn.setFixedSize(32, 32)
            tip(btn, "在进程管理中查看")
            btn.clicked.connect(lambda _=False, p=pid: self._goto_process(p))
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(btn, 0, Qt.AlignCenter)
            self.table.setCellWidget(i, 3, holder)
        self.stack.setCurrentIndex(1)

    def _goto_process(self, pid: str) -> None:
        win = self.window()
        if not hasattr(win, "goto"):
            return
        win.goto("process")
        page = win.page("process") if hasattr(win, "page") else None
        search = getattr(page, "search", None)
        if search is not None:
            search.setText(str(pid))


# ================================================================ 图片处理
class PreviewCanvas(QWidget):
    """按比例居中绘制预览图；透明区域显示棋盘格。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: QImage | None = None
        self._busy = False
        self.setMinimumHeight(420)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        qconfig.themeChanged.connect(self.update)

    def set_image(self, image: QImage | None) -> None:
        self._image = image
        self.update()

    def set_busy(self, on: bool) -> None:
        self._busy = on
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QColor(theme.BORDER))
        p.setBrush(QColor(theme.CARD_ALT))
        p.drawRoundedRect(r, 8, 8)
        if self._image is None or self._image.isNull():
            p.setPen(QColor(theme.TEXT_FAINT))
            p.drawText(r, Qt.AlignCenter, "正在生成预览…" if self._busy else "选择图片后在这里实时预览效果")
            p.end()
            return
        img = self._image
        area = r.adjusted(14, 14, -14, -14)
        scale = min(area.width() / img.width(), area.height() / img.height(), 1.0 if img.width() > 200 else 4.0)
        w, h = img.width() * scale, img.height() * scale
        target = QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)
        # 棋盘格
        p.save()
        p.setClipRect(target)
        p.setPen(Qt.NoPen)
        a, b = (QColor("#3A404C"), QColor("#323843")) if isDarkTheme() else (QColor("#FFFFFF"), QColor("#E9EDF3"))
        cell = 10
        y = target.top()
        row = 0
        while y < target.bottom():
            x = target.left()
            col = row
            while x < target.right():
                p.setBrush(a if col % 2 == 0 else b)
                p.drawRect(QRectF(x, y, cell, cell))
                x += cell
                col += 1
            y += cell
            row += 1
        p.restore()
        p.drawImage(target, img)
        p.setPen(QColor(theme.BORDER_STRONG))
        p.setBrush(Qt.NoBrush)
        p.drawRect(target)
        p.end()


class ImageView(ToolView):
    ROTATIONS = (("0", "不旋转", 0), ("cw", "顺时针 90°", -90), ("180", "180°", 180), ("ccw", "逆时针 90°", 90))
    POSITIONS = (("右下角", "br"), ("左下角", "bl"), ("右上角", "tr"), ("左上角", "tl"), ("居中", "center"))

    def __init__(self, hub, parent=None):
        super().__init__(hub, parent)
        self.paths: list[str] = []
        self.dims: tuple[int, int] | None = None
        self.out_dir = ""
        self._rotation = 0
        self._pending = False
        self._preview_job = None
        self._processing = False
        self._completed_dir = ""
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(220)
        self._debounce.timeout.connect(self._request_preview)

        side = Card("图片与选项", icon=FIF.PHOTO, spacing=10)
        self.drop = DropArea("files", "拖入图片，或点击选择", "PNG、JPG、WEBP、BMP、TIFF、GIF",
                             IMAGE_FILTER, FIF.PHOTO)
        self.drop.picked.connect(self._set_paths)
        side.body.addWidget(self.drop)
        self.pick_row = QWidget()
        pr = QHBoxLayout(self.pick_row)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.addWidget(caption("预览", wrap=False))
        self.pick = ComboBox()
        self.pick.currentIndexChanged.connect(lambda _i: self._load_dims())
        pr.addWidget(self.pick, 1)
        self.pick_row.hide()
        side.body.addWidget(self.pick_row)
        side.body.addWidget(hline())
        side.body.addWidget(BodyLabel("旋转"))
        self.rot_seg = SegmentedWidget()
        for key, text, deg in self.ROTATIONS:
            self.rot_seg.addItem(key, text, onClick=lambda _checked=False, d=deg: self._set_rotation(d))
        self.rot_seg.setCurrentItem("0")
        side.body.addWidget(self.rot_seg)
        self.crop_sw = switch(False)
        self.crop_sw.checkedChanged.connect(self._crop_toggled)
        side.body.addLayout(field("裁剪", self.crop_sw))
        self.crop_box = QWidget()
        grid = QGridLayout(self.crop_box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.spins = {}
        for i, (key, label) in enumerate((("x", "左边距 X"), ("y", "上边距 Y"), ("w", "宽度"), ("h", "高度"))):
            s = SpinBox()
            s.setRange(0, 100000)
            s.setSuffix(" px")
            s.valueChanged.connect(lambda _v: self._changed())
            self.spins[key] = s
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(caption(label, wrap=False))
            cell.addWidget(s)
            grid.addLayout(cell, i // 2, i % 2)
        reset_crop = TransparentPushButton(FIF.RETURN, "恢复完整范围")
        reset_crop.clicked.connect(self._reset_crop)
        grid.addWidget(reset_crop, 2, 0, 1, 2)
        self.crop_box.hide()
        side.body.addWidget(self.crop_box)
        side.body.addWidget(BodyLabel("文字水印"))
        wm = QHBoxLayout()
        wm.setSpacing(8)
        self.watermark = LineEdit()
        self.watermark.setPlaceholderText("可选，例如 © 2026 Nebula")
        self.watermark.setClearButtonEnabled(True)
        self.watermark.textChanged.connect(lambda _t: self._changed())
        wm.addWidget(self.watermark, 1)
        self.position = ComboBox()
        for text, _key in self.POSITIONS:
            self.position.addItem(text)
        self.position.currentIndexChanged.connect(lambda _i: self._changed())
        wm.addWidget(self.position)
        side.body.addLayout(wm)
        side.body.addWidget(hline())
        out = QHBoxLayout()
        out.setSpacing(8)
        out.addWidget(BodyLabel("输出到"))
        self.out_label = ElidedCaptionLabel("与第一张图片相同的文件夹", mode=Qt.ElideMiddle)
        out.addWidget(self.out_label, 1)
        self.out_btn = PushButton(FIF.FOLDER, "更改…")
        self.out_btn.clicked.connect(self._pick_out)
        out.addWidget(self.out_btn)
        side.body.addLayout(out)
        self.run_btn = PrimaryPushButton(FIF.PLAY, "处理图片")
        self.run_btn.setMinimumHeight(34)
        self.run_btn.clicked.connect(self.process)
        side.body.addWidget(self.run_btn)
        side.body.addWidget(caption("输出为新的 PNG 文件（追加 _processed），不修改原图，不保留 EXIF"))

        main = Card("实时预览", icon=FIF.VIEW)
        self.size_pill = StatusPill("—", "gray")
        self.size_pill.hide()
        main.head_right.addWidget(self.size_pill)
        self.canvas = PreviewCanvas()
        main.body.addWidget(self.canvas, 1)
        self.info = ElidedCaptionLabel("")
        self.info.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        main.body.addWidget(self.info)
        self.result_row = QWidget()
        rr = QHBoxLayout(self.result_row)
        rr.setContentsMargins(0, 0, 0, 0)
        self.result_label = ElidedBodyLabel("")
        rr.addWidget(self.result_label, 1)
        self.open_btn = PushButton(FIF.FOLDER, "打开输出文件夹")
        self.open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self._completed_dir)))
        rr.addWidget(self.open_btn)
        self.result_row.hide()
        main.body.addWidget(self.result_row)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(TwoPane(side, main, side_width=360))
        DropFilter(self, self._dropped, lambda ps: any(os.path.splitext(p)[1].lower() in IMAGE_EXT for p in ps))
        self._sync()

    # ---- 输入
    def _dropped(self, paths) -> None:
        self.drop.set_paths([p for p in paths if os.path.splitext(p)[1].lower() in IMAGE_EXT])

    def _set_paths(self, paths) -> None:
        self.paths = [p for p in paths if os.path.splitext(p)[1].lower() in IMAGE_EXT]
        self.pick.blockSignals(True)
        self.pick.clear()
        for p in self.paths:
            self.pick.addItem(os.path.basename(p))
        self.pick.blockSignals(False)
        self.pick_row.setVisible(len(self.paths) > 1)
        self.result_row.hide()
        self._sync()
        self._load_dims()

    def _current(self) -> str:
        i = self.pick.currentIndex()
        return self.paths[i] if 0 <= i < len(self.paths) else ""

    def can_release(self):
        return not self.paths and not self._debounce.isActive()

    def _load_dims(self) -> None:
        path = self._current()
        self.dims = None
        self.canvas.set_image(None)
        self.size_pill.hide()
        self.info.setText("")
        if not path:
            return
        from core.image_processing import image_size
        try:
            self.dims = image_size(path)
        except Exception as exc:  # noqa: BLE001
            notify(self, "error", "无法打开图片", str(exc))
            return
        w, h = self.dims
        for key, limit in (("x", w - 1), ("y", h - 1), ("w", w), ("h", h)):
            self.spins[key].blockSignals(True)
            self.spins[key].setMaximum(max(0, limit))
            self.spins[key].blockSignals(False)
        if self.crop_sw.isChecked() and not self.spins["w"].value():
            self._reset_crop()
        self._changed()

    def _reset_crop(self) -> None:
        if self.dims:
            for key, v in (("x", 0), ("y", 0), ("w", self.dims[0]), ("h", self.dims[1])):
                self.spins[key].blockSignals(True)
                self.spins[key].setValue(v)
                self.spins[key].blockSignals(False)
            self._changed()

    def _crop_toggled(self, on) -> None:
        self.crop_box.setVisible(on)
        if on and not self.spins["w"].value():
            self._reset_crop()
        self._changed()

    def _set_rotation(self, deg) -> None:
        self._rotation = deg
        self._changed()

    def _options(self) -> dict:
        crop = (0, 0, 0, 0)
        if self.crop_sw.isChecked():
            crop = tuple(self.spins[k].value() for k in ("x", "y", "w", "h"))
        return dict(rotation=self._rotation, crop=crop, watermark=self.watermark.text().strip(),
                    position=self.POSITIONS[max(0, self.position.currentIndex())][1])

    def _target_dir(self) -> str:
        return self.out_dir or (os.path.dirname(self.paths[0]) if self.paths else "")

    def _pick_out(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出文件夹", self._target_dir())
        if folder:
            self.out_dir = os.path.normpath(folder)
            self._sync()

    def _sync(self) -> None:
        n = len(self.paths)
        self.run_btn.setText(f"处理 {n} 张图片" if n > 1 else "处理图片")
        self.run_btn.setEnabled(n > 0 and not self._processing)
        target = self._target_dir()
        self.out_label.setText(target or "与第一张图片相同的文件夹")

    def _changed(self) -> None:
        self._debounce.start()

    # ---- 预览
    def _request_preview(self) -> None:
        path = self._current()
        if not path or not self.isVisible():
            return
        if self._preview_job is not None:
            self._pending = True
            return
        from core.image_processing import preview
        opts = self._options()
        self.canvas.set_busy(True)
        def current():
            return self.isVisible() and path == self._current() and opts == self._options()
        self._preview_job = self.run(lambda: preview(path, **opts),
                                     lambda result: current() and self._on_preview(result),
                                     on_error=lambda msg: current() and self._on_preview_error(msg))
        self._preview_job.finished.connect(self._preview_finished)

    def _preview_finished(self) -> None:
        self._preview_job = None
        self.canvas.set_busy(False)
        if self._pending:
            self._pending = False
            self._request_preview()

    def _on_preview(self, res) -> None:
        img = QImage(res["data"], res["width"], res["height"], res["width"] * 4, QImage.Format_RGBA8888).copy()
        self.canvas.set_image(img)
        self.size_pill.set_state(f"{res['out_w']} × {res['out_h']} px", "blue")
        self.size_pill.show()
        self.info.setText(f"原图 {res['src_w']} × {res['src_h']} px  →  输出 {res['out_w']} × {res['out_h']} px · PNG")
        self.info.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))

    def _on_preview_error(self, msg) -> None:
        self.canvas.set_image(None)
        self.size_pill.set_state("无法预览", "red")
        self.size_pill.show()
        self.info.setText(msg.split(": ", 1)[-1])
        self.info.setTextColor(QColor(theme._LIGHT["RED"]), QColor(theme._DARK["RED"]))

    # ---- 执行
    def process(self) -> None:
        if not self.paths:
            notify(self, "warning", "请先选择图片")
            return
        dest = self._target_dir()
        if not dest or not os.path.isdir(dest):
            notify(self, "warning", "输出文件夹不可用", "请重新选择输出位置")
            return
        from core.image_processing import process_images
        opts = self._options()
        paths = list(self.paths)
        self._processing = True
        self.result_row.hide()

        def done(rows):
            self._completed_dir = dest
            ok = sum(r.startswith("完成") for r in rows)
            fail = [r for r in rows if not r.startswith("完成")]
            self.result_row.show()
            self.result_label.setText(f"已输出 {ok} 张" + (f"，失败 {len(fail)} 张" if fail else "") + f" · {dest}")
            if fail:
                notify(self, "warning", "部分图片处理失败", "\n".join(fail[:3]), duration=6000)
            else:
                notify(self, "success", "处理完成", f"已输出 {ok} 张 PNG 图片")

        def finished():
            self._processing = False
            self._sync()
        self.run(lambda: process_images(paths, dest, **opts), done, self.run_btn, "处理中…",
                 on_finished=finished)

    # ---- 生命周期：离开时释放预览图
    def on_leave(self) -> None:
        self._debounce.stop()
        self._pending = False
        self.canvas.set_image(None)

    def on_enter(self) -> None:
        if self.paths:
            self._changed()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self.paths and self.canvas._image is None:
            self._changed()
