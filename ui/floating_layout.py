"""性能浮窗的布局、指标和顺序编辑器，确认后一次应用。"""
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, CheckBox, FluentIcon as FIF, MessageBoxBase, SegmentedWidget,
    SubtitleLabel, TransparentPushButton, TransparentToolButton,
)

from core.config import DEFAULT_METRICS, FLOAT_METRICS, valid_metrics


class LayoutDialog(MessageBoxBase):
    def __init__(self, cfg, parent):
        super().__init__(parent)
        self.widget.setMinimumWidth(400)
        self.yesButton.setText("应用")
        self.cancelButton.setText("取消")
        self.viewLayout.setSpacing(9)
        title = QHBoxLayout()
        title.addWidget(SubtitleLabel("自定义性能浮窗"))
        title.addStretch()
        reset = TransparentPushButton(FIF.SYNC, "恢复默认")
        reset.clicked.connect(lambda: self._load("compact", DEFAULT_METRICS))
        title.addWidget(reset)
        self.viewLayout.addLayout(title)
        self.style_selector = SegmentedWidget()
        self.style_selector.addItem("compact", "紧凑横条")
        self.style_selector.addItem("detail", "详细曲线")
        self.viewLayout.addWidget(self.style_selector)
        self.viewLayout.addWidget(CaptionLabel("勾选要显示的指标，用箭头调整顺序。"))
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        self.viewLayout.addLayout(self.rows)
        self.controls = {}
        self.order = []
        for key, name in FLOAT_METRICS.items():
            row = QWidget(self.widget)
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 2, 0, 2)
            box = CheckBox(name, row)
            box.stateChanged.connect(self._sync)
            line.addWidget(box, 1)
            up = TransparentToolButton(FIF.UP, row)
            down = TransparentToolButton(FIF.DOWN, row)
            for button, direction, label in ((up, -1, "上移"), (down, 1, "下移")):
                button.setAccessibleName(label + name)
                button.setToolTip(label)
                button.clicked.connect(lambda _=False, k=key, d=direction: self.move_item(k, d))
                line.addWidget(button)
            self.controls[key] = row, box, up, down
        self.note = CaptionLabel()
        self.viewLayout.addWidget(self.note)
        self._load(cfg.floating_layout, cfg.floating_metrics)

    def _load(self, layout, selected):
        self.style_selector.setCurrentItem(layout)
        selected = valid_metrics(selected)
        self.order = [*selected, *(key for key in FLOAT_METRICS if key not in selected)]
        for i, key in enumerate(self.order):
            row, box, *_ = self.controls[key]
            self.rows.removeWidget(row)
            self.rows.insertWidget(i, row)
            box.setChecked(key in selected)
        self._sync()

    def move_item(self, key, delta):
        pos = self.order.index(key)
        dest = pos + delta
        if 0 <= dest < len(self.order):
            self.order.insert(dest, self.order.pop(pos))
            row = self.controls[key][0]
            self.rows.removeWidget(row)
            self.rows.insertWidget(dest, row)
            self._sync()

    def _sync(self, *_):
        for i, key in enumerate(self.order):
            _, _, up, down = self.controls[key]
            up.setEnabled(i > 0)
            down.setEnabled(i < len(self.order) - 1)
        selected = self.selected()
        self.yesButton.setEnabled(bool(selected))
        self.note.setText("至少选择一个指标" if not selected else
                          " · ".join(FLOAT_METRICS[key] for key in selected))

    def selected(self):
        return [key for key in self.order if self.controls[key][1].isChecked()]

    def layout_name(self):
        return self.style_selector.currentRouteKey()
