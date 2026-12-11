"""工具页：图片格式批量转换（PNG/JPG/WEBP/BMP/TIFF）。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPainter, QColor, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QSlider, QSpinBox, QListWidget, QFileDialog, QMessageBox, QLineEdit,
    QScrollArea, QFrame, QAbstractSpinBox,
)

from ui import theme
from ui.widgets import make_card, card_header, MiniBar, badge, ToggleSwitch
from core import image_convert
from core.config import get_settings


class _ImageList(QListWidget):
    """空列表时绘制提示文字，并接收文件拖放。"""

    dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DropOnly)
        self.setWordWrap(False)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.dropped.emit(paths)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.count():
            return
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.viewport().rect()
        f = QFont(self.font())
        f.setPointSizeF(10.0)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT_FAINT))
        p.drawText(
            r.adjusted(0, -20, 0, -20),
            Qt.AlignCenter,
            "把图片或文件夹拖到这里\n也可以点击上方按钮选择",
        )
        p.end()


class _ConvertWorker(QThread):
    progress = Signal(int, int, str)
    done = Signal(list)

    def __init__(self, files: list[str], fmt: str, quality: int,
                 max_side: int, out_dir: str, parent=None):
        super().__init__(parent)
        self._files = files
        self._fmt = fmt
        self._quality = quality
        self._max_side = max_side
        self._out_dir = out_dir

    def run(self) -> None:
        results = []
        total = len(self._files)
        for i, src in enumerate(self._files):
            self.progress.emit(i, total, os.path.basename(src))
            results.append(image_convert.convert_one(
                src, self._out_dir, self._fmt, self._quality, self._max_side
            ))
        self.done.emit(results)


class ToolsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = get_settings()
        self._files: list[str] = []
        self._worker = None

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        inner = QWidget()
        scroll.setWidget(inner)

        root = QVBoxLayout(inner)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(14)

        cols = QHBoxLayout()
        cols.setSpacing(14)

        # ---------- 来源 ----------
        left, left_lay = make_card()
        head = QHBoxLayout()
        head.addWidget(card_header("待转换图片"))
        head.addStretch(1)
        self.count_badge = badge("0 张", theme.PRIMARY, theme.PRIMARY_SOFT)
        head.addWidget(self.count_badge)
        left_lay.addLayout(head)

        btns = QHBoxLayout()
        add_files = QPushButton("选择图片")
        add_files.clicked.connect(self._pick_files)
        add_dir = QPushButton("选择文件夹")
        add_dir.clicked.connect(self._pick_dir)
        clear = QPushButton("清空")
        clear.setObjectName("Ghost")
        clear.clicked.connect(self._clear)
        btns.addWidget(add_files)
        btns.addWidget(add_dir)
        btns.addStretch(1)
        btns.addWidget(clear)
        left_lay.addLayout(btns)

        self.list = _ImageList()
        self.list.dropped.connect(self._add_paths)
        self.list.setMinimumHeight(260)
        self.list.setStyleSheet(
            f"QListWidget {{ background:{theme.CARD_ALT}; border:1px solid {theme.BORDER};"
            f" border-radius:10px; padding:6px; }}"
            f"QListWidget::item {{ padding:5px 6px; border-radius:6px; }}"
            f"QListWidget::item:selected {{ background:{theme.PRIMARY_SOFT}; color:{theme.TEXT}; }}"
        )
        left_lay.addWidget(self.list, 1)
        cols.addWidget(left, 1)

        # ---------- 参数 ----------
        right, right_lay = make_card()
        right.setMaximumWidth(380)
        right_lay.addWidget(card_header("输出设置"))

        fmt_row = QHBoxLayout()
        fmt_row.addWidget(self._label("目标格式"))
        fmt_row.addStretch(1)
        self.fmt_combo = QComboBox()
        for name in image_convert.FORMATS:
            self.fmt_combo.addItem(name, name)
        self.fmt_combo.setCurrentText(self.cfg.convert_format)
        self.fmt_combo.currentIndexChanged.connect(self._sync_lossy)
        fmt_row.addWidget(self.fmt_combo)
        right_lay.addLayout(fmt_row)

        q_row = QHBoxLayout()
        self.q_label = self._label("质量")
        q_row.addWidget(self.q_label)
        self.q_slider = QSlider(Qt.Horizontal)
        self.q_slider.setRange(40, 100)
        self.q_slider.setValue(self.cfg.convert_quality)
        self.q_slider.valueChanged.connect(
            lambda v: self.q_val.setText(f"{v}")
        )
        self.q_val = QLabel(str(self.cfg.convert_quality))
        self.q_val.setFixedWidth(28)
        self.q_val.setAlignment(Qt.AlignRight)
        self.q_val.setStyleSheet("background:transparent; font-weight:600;")
        q_row.addWidget(self.q_slider, 1)
        q_row.addWidget(self.q_val)
        right_lay.addLayout(q_row)

        size_row = QHBoxLayout()
        size_row.addWidget(self._label("长边限制"))
        size_row.addStretch(1)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(0, 20000)
        self.size_spin.setSingleStep(256)
        self.size_spin.setSpecialValueText("原始尺寸")
        self.size_spin.setSuffix(" px")
        self.size_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.size_spin.setValue(self.cfg.convert_max_side)
        size_row.addWidget(self.size_spin)
        right_lay.addLayout(size_row)

        dir_row = QHBoxLayout()
        dir_row.addWidget(self._label("输出到原图目录"))
        dir_row.addStretch(1)
        self.same_dir = ToggleSwitch()
        self.same_dir.setChecked(not bool(self.cfg.convert_dir))
        self.same_dir.toggled.connect(self._sync_dir)
        dir_row.addWidget(self.same_dir)
        right_lay.addLayout(dir_row)

        self.dir_edit = QLineEdit(self.cfg.convert_dir)
        self.dir_edit.setPlaceholderText("选择输出目录…")
        right_lay.addWidget(self.dir_edit)
        pick_dir = QPushButton("浏览…")
        pick_dir.clicked.connect(self._pick_out_dir)
        right_lay.addWidget(pick_dir)
        self._sync_dir()

        right_lay.addSpacing(4)
        self.progress = MiniBar(theme.PRIMARY, show_text=False, height=4)
        self.progress.hide()
        right_lay.addWidget(self.progress)

        self.status = QLabel("选择图片后开始转换")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(
            f"color:{theme.TEXT_SUB}; font-size:12px; background:transparent;"
        )
        right_lay.addWidget(self.status)

        self.run_btn = QPushButton("开始转换")
        self.run_btn.setObjectName("Primary")
        self.run_btn.setMinimumHeight(38)
        self.run_btn.clicked.connect(self._run)
        right_lay.addWidget(self.run_btn)

        foot = QLabel(
            "输出格式：PNG / JPEG / WEBP / BMP / TIFF\n"
            "不覆盖原文件，重名会自动追加序号；支持多选与整目录递归。"
        )
        foot.setWordWrap(True)
        foot.setStyleSheet(
            f"color:{theme.TEXT_FAINT}; font-size:11px; background:transparent;"
            f" padding-top:8px;"
        )
        right_lay.addWidget(foot)
        right_lay.addStretch(1)
        cols.addWidget(right, 0)

        root.addLayout(cols, 1)

    # ---------- 辅助 ----------
    @staticmethod
    def _label(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("Muted")
        lab.setStyleSheet("background: transparent; font-size: 12px;")
        return lab

    def _sync_lossy(self) -> None:
        lossy = image_convert.FORMATS[self.fmt_combo.currentData()]["lossy"]
        self.q_slider.setEnabled(lossy)
        self.q_val.setEnabled(lossy)

    def _sync_dir(self) -> None:
        manual = not self.same_dir.isChecked()
        self.dir_edit.setEnabled(manual)

    # ---------- 选取 ----------
    def _pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.ico)",
        )
        if files:
            self._add(files)

    def _pick_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择图片文件夹")
        if folder:
            found = image_convert.collect_images([folder])
            if not found:
                QMessageBox.information(self, "提示", "该文件夹下没有找到支持的图片。")
                return
            self._add(found)

    def _pick_out_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if folder:
            self.same_dir.setChecked(False)
            self.dir_edit.setText(folder)

    def _add_paths(self, paths: list[str]) -> None:
        """拖入的路径可能是文件夹，统一展开成图片列表。"""
        files = image_convert.collect_images(paths)
        if not files:
            QMessageBox.information(self, "提示", "没有找到支持的图片文件。")
            return
        self._add(files)

    def _add(self, files: list[str]) -> None:
        existing = {os.path.normcase(f) for f in self._files}
        added = 0
        for f in files:
            key = os.path.normcase(f)
            if key in existing:
                continue
            existing.add(key)
            self._files.append(f)
            self.list.addItem(os.path.basename(f))
            added += 1
        self.count_badge.setText(f"{len(self._files)} 张")
        self.status.setText(f"已添加 {added} 张，共 {len(self._files)} 张")
        self.list.viewport().update()

    def _clear(self) -> None:
        self._files.clear()
        self.list.clear()
        self.count_badge.setText("0 张")
        self.status.setText("选择图片后开始转换")

    # ---------- 转换 ----------
    def _run(self) -> None:
        if not self._files:
            QMessageBox.information(self, "提示", "请先选择要转换的图片。")
            return
        fmt = self.fmt_combo.currentData()
        out_dir = "" if self.same_dir.isChecked() else self.dir_edit.text().strip()
        if not self.same_dir.isChecked() and not out_dir:
            QMessageBox.information(self, "提示", "请选择输出目录，或勾选「与原图相同」。")
            return

        # 记住偏好
        self.cfg.convert_format = fmt
        self.cfg.convert_quality = self.q_slider.value()
        self.cfg.convert_max_side = self.size_spin.value()
        self.cfg.convert_dir = out_dir
        self.cfg.save()

        self.run_btn.setEnabled(False)
        self.run_btn.setText("转换中…")
        self.progress.show()
        self.progress.set_value(0)

        self._worker = _ConvertWorker(
            list(self._files), fmt, self.q_slider.value(),
            self.size_spin.value(), out_dir, self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_progress(self, done: int, total: int, name: str) -> None:
        self.progress.set_value(done / max(total, 1) * 100)
        self.status.setText(f"转换中 {done + 1}/{total}：{name}")

    def _on_done(self, results: list) -> None:
        self.progress.set_value(100)
        self.progress.hide()
        self.run_btn.setEnabled(True)
        self.run_btn.setText("开始转换")

        ok = [r for r in results if r.ok]
        fail = [r for r in results if not r.ok]
        before = sum(r.before for r in ok)
        after = sum(r.after for r in ok)
        saved = before - after
        pct = (saved / before * 100) if before else 0

        text = f"完成 {len(ok)}/{len(results)} 张"
        if ok:
            text += f"，体积 {before / 1048576:.1f}MB → {after / 1048576:.1f}MB"
            if saved > 0:
                text += f"（减少 {pct:.0f}%）"
        if fail:
            text += f"；{len(fail)} 张失败（{fail[0].error}）"
        self.status.setText(text)

        if fail:
            QMessageBox.warning(self, "部分失败", text)
        if self._worker is not None:
            self._worker.wait(500)
            self._worker = None
