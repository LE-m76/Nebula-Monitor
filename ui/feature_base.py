"""Shared Fluent building blocks for feature pages."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidgetItem, QHeaderView, QAbstractItemView
from qfluentwidgets import TableWidget, PushButton, CaptionLabel, FluentIcon
from ui.common import BasePage, Card, TaskWorker, notify


def table(headers, height=300):
    t = TableWidget()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    t.setMinimumHeight(height)
    return t


def fill(t, rows):
    scroll = t.verticalScrollBar().value()
    selected = t.currentRow()
    t.setUpdatesEnabled(False)
    try:
        t.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                t.setItem(i,j,item)
        if 0 <= selected < len(rows):
            t.selectRow(selected)
        t.verticalScrollBar().setValue(scroll)
    finally:
        t.setUpdatesEnabled(True)


class DetailCard(Card):
    """A keyboard-accessible Fluent card for opening a detail view."""

    def __init__(self, title, icon, description, activate):
        super().__init__(title, icon=icon)
        self.setClickEnabled(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        arrow = PushButton(FluentIcon.CHEVRON_RIGHT, "查看")
        arrow.clicked.connect(activate)
        self.head_right.addWidget(arrow)
        if description:
            caption = CaptionLabel(description)
            caption.setWordWrap(True)
            self.body.addWidget(caption)
        self.clicked.connect(activate)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            super().mouseReleaseEvent(event)
        else:
            event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class FeaturePage(BasePage):
    def __init__(self,name,title,subtitle='',parent=None):
        super().__init__(name,title,subtitle,parent)
        self._tasks = []
        self.status = CaptionLabel('')
        self.status.setWordWrap(True)
        self.vbox.addWidget(self.status)
        self.button('返回概览',lambda:self.window().goto('overview'))

    def button(self, text, fn, layout=None):
        b = PushButton(text)
        b.clicked.connect(fn)
        (layout if layout is not None else self.actions).addWidget(b)
        return b

    def run(self, fn, done, button=None, *, progress=None, on_error=None):
        if button is not None:
            button.setEnabled(False)
        worker = TaskWorker(fn, with_progress=progress is not None)
        self._tasks.append(worker)
        worker.done.connect(done)
        worker.failed.connect(on_error if on_error is not None else self._error)
        if progress is not None:
            worker.progress.connect(progress)
        worker.finished.connect(lambda: self._finished(worker,button))
        worker.start()
        return worker

    def _error(self,msg):
        self.status.setText(msg)
        notify(self,'error','操作失败',msg)

    def _finished(self,worker,button):
        if button is not None:
            button.setEnabled(True)
        if worker in self._tasks:
            self._tasks.remove(worker)
        worker.deleteLater()

    def card(self,title,hint=''):
        c = Card(title,hint)
        self.vbox.addWidget(c)
        return c
