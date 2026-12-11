"""设置页：常规、采集与性能、托盘、清理、界面、高级。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
    QComboBox, QSpinBox, QSlider, QScrollArea, QMessageBox, QFrame, QAbstractSpinBox,
)

from ui import theme
from ui.widgets import make_card, card_header, ToggleSwitch
from core import config, optimizer
from core.config import get_settings, reset_settings


def _label(text: str, hint: str = "") -> QWidget:
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(1)
    lab = QLabel(text)
    lab.setStyleSheet("background: transparent; font-size: 12.5px;")
    lay.addWidget(lab)
    if hint:
        h = QLabel(hint)
        h.setStyleSheet(
            f"background: transparent; color:{theme.TEXT_FAINT}; font-size: 11px;"
        )
        lay.addWidget(h)
    return box


def _row(left: QWidget, right: QWidget) -> QWidget:
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 2, 0, 2)
    lay.setSpacing(12)
    lay.addWidget(left, 1)
    lay.addWidget(right, 0, Qt.AlignRight)
    return box


class SettingsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_changed = None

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

        # ---------- 常规 ----------
        c1, l1 = make_card()
        l1.addWidget(card_header("常规"))
        self.autostart = ToggleSwitch()
        l1.addWidget(_row(
            _label("开机自动启动", "写入当前用户启动项，可随时关闭"),
            self.autostart,
        ))
        self.start_min = ToggleSwitch()
        l1.addWidget(_row(_label("启动时直接最小化到托盘"), self.start_min))
        root.addWidget(c1)

        # ---------- 采集与性能 ----------
        c2, l2 = make_card()
        l2.addWidget(card_header("采集与性能", "刷新越慢越省电"))

        self.refresh_combo = QComboBox()
        for ms, txt in ((500, "0.5 秒"), (1000, "1 秒"), (1500, "1.5 秒"),
                        (2000, "2 秒"), (3000, "3 秒"), (5000, "5 秒")):
            self.refresh_combo.addItem(txt, ms)
        l2.addWidget(_row(_label("界面刷新间隔"), self.refresh_combo))

        self.hist_spin = QSpinBox()
        self.hist_spin.setRange(20, 180)
        self.hist_spin.setSingleStep(10)
        self.hist_spin.setSuffix(" 点")
        self.hist_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.hist_spin.setFixedWidth(96)
        self.hist_spin.setAlignment(Qt.AlignCenter)
        l2.addWidget(_row(_label("历史曲线点数", "影响折线长度"), self.hist_spin))

        self.animations = ToggleSwitch()
        l2.addWidget(_row(
            _label("界面动画", "关闭后仪表直接跳变，CPU 占用更低"),
            self.animations,
        ))
        self.pause_hidden = ToggleSwitch()
        l2.addWidget(_row(
            _label("窗口隐藏时暂停采集", "最小化到托盘后进一步省电"),
            self.pause_hidden,
        ))
        root.addWidget(c2)

        # ---------- 托盘 ----------
        c3, l3 = make_card()
        l3.addWidget(card_header("托盘与窗口"))
        self.tray_show = ToggleSwitch()
        l3.addWidget(_row(_label("在右下角显示托盘图标"), self.tray_show))
        self.min_tray = ToggleSwitch()
        l3.addWidget(_row(_label("最小化时进入托盘"), self.min_tray))
        self.close_tray = ToggleSwitch()
        l3.addWidget(_row(_label("关闭窗口时最小化到托盘而非退出"), self.close_tray))
        self.tray_notify = ToggleSwitch()
        l3.addWidget(_row(_label("托盘操作显示通知"), self.tray_notify))
        self.tray_click = ToggleSwitch()
        l3.addWidget(_row(_label("单击托盘图标切换显示 / 隐藏"), self.tray_click))
        root.addWidget(c3)

        # ---------- 清理 ----------
        c4, l4 = make_card()
        l4.addWidget(card_header("内存清理项"))
        self.c_ws = ToggleSwitch()
        self.c_standby = ToggleSwitch()
        self.c_modified = ToggleSwitch()
        self.c_combined = ToggleSwitch()
        self.c_cache = ToggleSwitch()
        for lab, w, hint in (
            ("裁剪进程工作集", self.c_ws, "安全，仅换出物理内存"),
            ("清理待机列表（文件缓存）", self.c_standby, "需要较高权限，失败自动跳过"),
            ("刷新修改页列表", self.c_modified, ""),
            ("清理合并内存列表", self.c_combined, "部分系统版本不支持"),
            ("清理低优先级系统缓存", self.c_cache, ""),
        ):
            l4.addWidget(_row(_label(lab, hint), w))

        self.auto_clean = ToggleSwitch()
        self.threshold = QSpinBox()
        self.threshold.setRange(60, 99)
        self.threshold.setSuffix(" %")
        self.threshold.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.threshold.setFixedWidth(88)
        self.threshold.setAlignment(Qt.AlignCenter)
        auto_box = QWidget()
        auto_box.setStyleSheet("background: transparent;")
        ab = QHBoxLayout(auto_box)
        ab.setContentsMargins(0, 0, 0, 0)
        ab.setSpacing(8)
        ab.addWidget(_label("占用超过阈值自动清理", "后台静默执行"))
        ab.addWidget(self.threshold)
        ab.addWidget(self.auto_clean)
        l4.addWidget(auto_box)
        self.auto_notify = ToggleSwitch()
        l4.addWidget(_row(_label("自动清理后发送托盘通知"), self.auto_notify))
        root.addWidget(c4)

        # ---------- 界面 ----------
        c5, l5 = make_card()
        l5.addWidget(card_header("界面"))

        self.accent_combo = QComboBox()
        for txt, val in (
            ("经典蓝", "#2563EB"), ("靛紫", "#7C3AED"),
            ("青绿", "#0EA5A4"), ("暖橙", "#EA580C"),
            ("石墨", "#475569"),
        ):
            self.accent_combo.addItem(txt, val)
        l5.addWidget(_row(_label("强调色"), self.accent_combo))

        self.compact = ToggleSwitch()
        l5.addWidget(_row(
            _label("紧凑布局", "缩小卡片间距，同屏显示更多信息"),
            self.compact,
        ))

        op_box = QWidget()
        op_box.setStyleSheet("background: transparent;")
        ob = QHBoxLayout(op_box)
        ob.setContentsMargins(0, 0, 0, 0)
        ob.setSpacing(8)
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(85, 100)
        self.opacity.setFixedWidth(160)
        self.opacity_val = QLabel("100%")
        self.opacity_val.setFixedWidth(40)
        self.opacity_val.setAlignment(Qt.AlignRight)
        self.opacity_val.setStyleSheet("background: transparent;")
        self.opacity.valueChanged.connect(
            lambda v: self.opacity_val.setText(f"{v}%")
        )
        ob.addWidget(self.opacity)
        ob.addWidget(self.opacity_val)
        l5.addWidget(_row(_label("窗口不透明度"), op_box))
        root.addWidget(c5)

        # ---------- 高级 ----------
        c6, l6 = make_card()
        l6.addWidget(card_header("高级"))
        open_cfg = QPushButton("打开配置目录")
        open_cfg.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(os.path.dirname(config.CONFIG_PATH))
            )
        )
        l6.addWidget(_row(
            _label("配置文件", config.CONFIG_PATH),
            open_cfg,
        ))
        self.reset_btn = QPushButton("恢复默认设置")
        self.reset_btn.clicked.connect(self._reset)
        l6.addWidget(_row(_label("重置全部选项", "不影响已安装程序"), self.reset_btn))
        root.addWidget(c6)

        # ---------- 保存 ----------
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.save_btn = QPushButton("保存并应用")
        self.save_btn.setObjectName("Primary")
        self.save_btn.clicked.connect(self._save)
        actions.addWidget(self.save_btn)
        root.addLayout(actions)
        root.addStretch(1)

        self.load_values()

    # ---------- 读写 ----------
    def load_values(self) -> None:
        s = get_settings()
        idx = self.refresh_combo.findData(s.refresh_ms)
        if idx >= 0:
            self.refresh_combo.setCurrentIndex(idx)
        self.hist_spin.setValue(s.history_points)

        self.animations.setChecked(s.animations)
        self.pause_hidden.setChecked(s.pause_when_hidden)
        self.start_min.setChecked(s.start_minimized)
        self.autostart.setChecked(optimizer.autostart_enabled())

        self.tray_show.setChecked(s.tray_show)
        self.min_tray.setChecked(s.minimize_to_tray)
        self.close_tray.setChecked(s.close_to_tray)
        self.tray_notify.setChecked(s.show_tray_notification)
        self.tray_click.setChecked(s.tray_click_toggle)

        self.c_ws.setChecked(s.clean_working_set)
        self.c_standby.setChecked(s.clean_standby_list)
        self.c_modified.setChecked(s.clean_modified_page)
        self.c_combined.setChecked(s.clean_combined_list)
        self.c_cache.setChecked(s.clean_system_cache)
        self.auto_clean.setChecked(s.auto_clean_memory)
        self.threshold.setValue(s.auto_clean_threshold)
        self.auto_notify.setChecked(s.auto_clean_notify)

        ai = self.accent_combo.findData(s.accent)
        if ai >= 0:
            self.accent_combo.setCurrentIndex(ai)
        self.compact.setChecked(s.compact)
        self.opacity.setValue(s.window_opacity)
        self.opacity_val.setText(f"{s.window_opacity}%")

    def _save(self) -> None:
        s = get_settings()
        s.refresh_ms = self.refresh_combo.currentData()
        s.history_points = self.hist_spin.value()
        s.animations = self.animations.isChecked()
        s.pause_when_hidden = self.pause_hidden.isChecked()
        s.start_minimized = self.start_min.isChecked()
        s.tray_show = self.tray_show.isChecked()
        s.minimize_to_tray = self.min_tray.isChecked()
        s.close_to_tray = self.close_tray.isChecked()
        s.show_tray_notification = self.tray_notify.isChecked()
        s.tray_click_toggle = self.tray_click.isChecked()

        s.clean_working_set = self.c_ws.isChecked()
        s.clean_standby_list = self.c_standby.isChecked()
        s.clean_modified_page = self.c_modified.isChecked()
        s.clean_combined_list = self.c_combined.isChecked()
        s.clean_system_cache = self.c_cache.isChecked()
        s.auto_clean_memory = self.auto_clean.isChecked()
        s.auto_clean_threshold = self.threshold.value()
        s.auto_clean_notify = self.auto_notify.isChecked()

        s.accent = self.accent_combo.currentData()
        s.compact = self.compact.isChecked()
        s.window_opacity = self.opacity.value()
        s.clamp()

        if optimizer.set_autostart(self.autostart.isChecked()) is False:
            QMessageBox.warning(
                self, "提示", "开机自启设置失败（可能被安全软件拦截），其余设置已保存。"
            )

        s.save()
        if self.on_changed:
            self.on_changed()
        QMessageBox.information(self, "已保存", "设置已保存并即时生效。")

    def _reset(self) -> None:
        confirm = QMessageBox.question(
            self, "恢复默认", "确定恢复全部默认设置吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        reset_settings()
        self.load_values()
        if self.on_changed:
            self.on_changed()
