import os
import threading
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog
from qfluentwidgets import LineEdit
from core.file_tools import scan_space
from core.sys_stats import fmt_bytes
from ui.feature_base import FeaturePage, table, fill


class StoragePage(FeaturePage):
    def __init__(self,parent=None):
        super().__init__('storage','空间分析','选择目录，定位占空间的文件夹与大文件；双击结果打开所在位置',parent)
        self.cancel = threading.Event()
        self.choose_btn = self.button('选择目录并扫描',self.choose)
        self.stop_btn = self.button('停止扫描',self.cancel.set)
        self.stop_btn.setEnabled(False)
        c = self.card('文件夹占用','按所选目录的第一级文件夹汇总，不跟随目录链接')
        self.path = LineEdit()
        self.path.setReadOnly(True)
        self.path.setPlaceholderText('尚未选择目录')
        c.body.addWidget(self.path)
        self.folders = table(['文件夹','占用空间'],260)
        c.body.addWidget(self.folders)
        c = self.card('最大的 100 个文件')
        self.files = table(['文件路径','大小'])
        c.body.addWidget(self.files)
        self.folders.cellDoubleClicked.connect(self.open_folder)
        self.files.cellDoubleClicked.connect(self.open_file)

    def choose(self):
        root = QFileDialog.getExistingDirectory(self,'选择分析目录')
        if not root:
            return
        self.path.setText(root)
        self.cancel.clear()
        self.stop_btn.setEnabled(True)
        self.status.setText('正在扫描…')
        worker = self.run(lambda:scan_space(root,progress=lambda s:self._scan_progress(s),cancel=self.cancel),self.loaded,self.choose_btn)
        # Progress is emitted from the worker and consumed on the GUI thread.
        worker.progress.connect(self.status.setText)
        self._scan_worker = worker
        worker.finished.connect(lambda:self.stop_btn.setEnabled(False))

    def _scan_progress(self,text):
        if hasattr(self,'_scan_worker'):
            self._scan_worker.progress.emit(text)

    def loaded(self,data):
        self.result = data
        fill(self.folders,[[n,fmt_bytes(s)] for n,s in data['folders']])
        fill(self.files,[[p,fmt_bytes(s)] for s,p in data['files']])
        self.status.setText(f'{"已停止，显示部分结果" if data["cancelled"] else "扫描完成"}：{data["count"]:,} 个文件，{data["skipped"]} 个文件无法读取')

    def open_folder(self,row,column):
        name = self.folders.item(row,0).text()
        root = self.path.text()
        target = root if name=='（当前目录文件）' else os.path.join(root,name)
        QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def open_file(self,row,column):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.files.item(row,0).text())))
