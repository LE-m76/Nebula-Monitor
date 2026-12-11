"""Fluent utility hub, preserving the existing image conversion page."""
from datetime import datetime
import ctypes
import os
from pathlib import Path
import time
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, LineEdit, SpinBox, CheckBox, BodyLabel, PlainTextEdit, MessageBox
from core import file_tools, windows_tools, updates
from ui.feature_base import FeaturePage, table, fill
from ui.common import notify
from ui.desktop_tools import ColorPicker, TopmostHotkey


class FilePathEdit(LineEdit):
    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self,event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.setText(url.toLocalFile())
                event.acceptProposedAction()
                return


class UtilitiesPage(FeaturePage):
    def __init__(self,parent=None):
        super().__init__('utilities','实用工具','文件、桌面与系统小工具',parent)
        self.selector = ComboBox()
        self.names = ['图片转换','文件校验','批量重命名','目录清单','屏幕取色','保持唤醒',
                      '窗口置顶','音频输出','计时提醒','文件占用','图片处理','版本更新']
        self.selector.addItems(self.names)
        self.actions.addWidget(self.selector)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.panels = {}
        self.current_panel = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.awake_until = 0
        self.remind_until = 0
        self.remind_repeat = 0
        self.hotkey = TopmostHotkey()
        self.hotkey.changed.connect(lambda text:self.status.setText(text))
        self.selector.currentIndexChanged.connect(self.switch)
        self.switch(0)

    def switch(self,index):
        if not 0 <= index < len(self.names):
            return
        panel = self.panels.get(index)
        if panel is self.current_panel and panel is not None:
            return
        if panel is None:
            if index == 0:
                from ui.tools_page import ImageConversionPanel
                panel = ImageConversionPanel(self.view)
            else:
                panel = QWidget(self.view)
                layout = QVBoxLayout(panel)
                layout.setContentsMargins(0,0,0,0)
                self._layout = layout
                getattr(self,['_','build_hash','build_rename','build_listing','build_color','build_awake',
                              'build_topmost','build_audio','build_reminder','build_owners','build_image','build_update'][index])()
                layout.addStretch(1)
            self.panels[index] = panel
        # Only the visible tool should set the scroll area's minimum size.
        if self.current_panel is not None:
            self.vbox.removeWidget(self.current_panel)
            self.current_panel.hide()
        self.current_panel = panel
        self.vbox.addWidget(panel)
        panel.show()
        self.status.setVisible(index != 0)
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)

    def section(self,title,hint=''):
        from ui.common import Card
        c = Card(title,hint)
        self._layout.addWidget(c)
        return c.body

    def edit(self,layout,placeholder='',value=''):
        e = FilePathEdit()
        e.setPlaceholderText(placeholder)
        e.setText(value)
        layout.addWidget(e)
        return e

    def spin(self,layout,label,low,high,value):
        row = QHBoxLayout()
        row.addWidget(BodyLabel(label))
        s = SpinBox()
        s.setRange(low,high)
        s.setValue(value)
        row.addWidget(s)
        row.addStretch(1)
        layout.addLayout(row)
        return s

    def output(self,layout):
        e = PlainTextEdit()
        e.setReadOnly(True)
        e.setMinimumHeight(140)
        layout.addWidget(e)
        return e

    def guard(self,fn):
        try:
            fn()
        except Exception as exc:
            self._error(str(exc))

    def build_hash(self):
        l = self.section('文件哈希校验','选择文件后计算 SHA-256 或 MD5，校验值可直接粘贴比对')
        self.hash_path = self.edit(l,'选择文件')
        self.button('选择文件',lambda:self.pick_file(self.hash_path),l)
        self.hash_kind = ComboBox()
        self.hash_kind.addItems(['SHA-256','MD5'])
        l.addWidget(self.hash_kind)
        self.hash_expected = self.edit(l,'可选：粘贴预期校验值')
        self.hash_output = self.output(l)
        self.hash_btn = self.button('计算并比对',self.hash_run,l)
        self.button('复制校验值',lambda:QApplication.clipboard().setText(getattr(self,'last_hash','')),l)

    def pick_file(self,target):
        path,_ = QFileDialog.getOpenFileName(self,'选择文件')
        if path:
            target.setText(path)

    def hash_run(self):
        path = self.hash_path.text()
        kind = ['sha256','md5'][self.hash_kind.currentIndex()]
        expected = self.hash_expected.text().strip().lower().replace(' ','')
        self.hash_output.setPlainText('正在计算…')
        def done(value):
            self.last_hash = value
            self.hash_output.setPlainText(value+('\n校验一致' if expected==value else '\n校验不一致') if expected else value)
        self.run(lambda:file_tools.hash_file(path,kind),done,self.hash_btn)

    def build_rename(self):
        l = self.section('批量重命名','先预览再执行；冲突时拒绝覆盖，支持日期前缀与序号')
        self.rename_paths = []
        self.button('选择文件',self.rename_choose,l)
        self.rename_search = self.edit(l,'查找文字（可留空）')
        self.rename_replace = self.edit(l,'替换为（可留空）')
        self.rename_prefix = self.edit(l,'前缀（可用 {date} 插入今天日期）')
        self.rename_number = CheckBox('添加序号')
        l.addWidget(self.rename_number)
        self.rename_start = self.spin(l,'起始序号',0,999999,1)
        self.rename_table = table(['原文件','新文件'],270)
        l.addWidget(self.rename_table)
        self.button('预览',lambda:self.guard(self.rename_preview),l)
        self.rename_btn = self.button('执行重命名',lambda:self.guard(self.rename_apply),l)

    def rename_choose(self):
        paths,_ = QFileDialog.getOpenFileNames(self,'选择文件')
        if paths:
            self.rename_paths = paths
            fill(self.rename_table,[[p,'待预览'] for p in paths])

    def rename_preview(self):
        prefix = self.rename_prefix.text().replace('{date}',datetime.now().strftime('%Y-%m-%d'))
        self.rename_current = file_tools.rename_plan(self.rename_paths,self.rename_search.text(),self.rename_replace.text(),
                                                    prefix,self.rename_start.value(),self.rename_number.isChecked())
        fill(self.rename_table,self.rename_current)
        return self.rename_current

    def rename_apply(self):
        plan = self.rename_preview()
        if not plan:
            return
        box = MessageBox('确认重命名',f'将按当前预览重命名 {len(plan)} 个文件。',self.window())
        if box.exec():
            def done(count):
                self.rename_paths = [b for a,b in plan]
                self.status.setText(f'已重命名 {count} 个文件')
            self.run(lambda:file_tools.apply_rename(plan),done,self.rename_btn)

    def build_listing(self):
        l = self.section('文件夹清单','将文件夹结构保存为 UTF-8 文本')
        self.list_path = self.edit(l,'选择文件夹')
        self.button('选择文件夹',lambda:self.pick_dir(self.list_path),l)
        self.list_recursive = CheckBox('包含子文件夹')
        self.list_recursive.setChecked(True)
        l.addWidget(self.list_recursive)
        self.list_output = self.output(l)
        self.list_btn = self.button('生成预览',self.list_preview,l)
        self.button('导出文本',self.list_save,l)

    def pick_dir(self,target):
        path = QFileDialog.getExistingDirectory(self,'选择文件夹')
        if path:
            target.setText(path)

    def list_preview(self):
        root = self.list_path.text()
        if not os.path.isdir(root):
            self.status.setText('请先选择有效文件夹')
            return
        recursive = self.list_recursive.isChecked()
        self.run(lambda:file_tools.directory_listing(root,recursive),self.list_output.setPlainText,self.list_btn)

    def list_save(self):
        path,_ = QFileDialog.getSaveFileName(self,'导出清单','directory.txt','文本 (*.txt)')
        if path:
            self.guard(lambda:Path(path).write_text(self.list_output.toPlainText(),encoding='utf-8'))

    def build_color(self):
        l = self.section('屏幕取色','将鼠标移到目标屏幕后开始取色；Esc 取消')
        self.color_hex = self.edit(l,'HEX')
        self.color_rgb = self.edit(l,'RGB')
        self.color_recent = ComboBox()
        from core.config import get_settings
        self.color_recent.addItems(get_settings().recent_colors)
        l.addWidget(self.color_recent)
        self.color_recent.currentTextChanged.connect(lambda text:QApplication.clipboard().setText(text))
        self.button('开始取色',self.pick_color,l)
        self.button('复制 HEX',lambda:QApplication.clipboard().setText(self.color_hex.text()),l)
        self.button('复制 RGB',lambda:QApplication.clipboard().setText(self.color_rgb.text()),l)

    def pick_color(self):
        self.picker = ColorPicker()
        self.picker.picked.connect(self.color_done)
        self.picker.show()
        self.picker.activateWindow()

    def color_done(self,hex_value,rgb):
        from core.config import get_settings
        self.color_hex.setText(hex_value)
        self.color_rgb.setText(rgb)
        self.color_recent.insertItem(0,hex_value)
        while self.color_recent.count()>12:
            self.color_recent.removeItem(12)
        self.color_recent.setCurrentIndex(0)
        QApplication.clipboard().setText(hex_value)
        settings = get_settings()
        settings.recent_colors = [hex_value,*[c for c in settings.recent_colors if c!=hex_value]][:12]
        settings.save()
        self.status.setText('颜色已复制')

    def build_awake(self):
        l = self.section('保持唤醒','仅在程序运行期间阻止休眠，到期或退出时自动恢复')
        self.awake_minutes = self.spin(l,'持续分钟',1,1440,30)
        self.awake_screen = CheckBox('同时保持屏幕点亮')
        l.addWidget(self.awake_screen)
        self.awake_status = BodyLabel('未启用')
        l.addWidget(self.awake_status)
        self.button('开始保持唤醒',lambda:self.guard(self.awake_start),l)
        self.button('停止',self.awake_stop,l)

    def awake_start(self):
        flags = 0x80000001 | (2 if self.awake_screen.isChecked() else 0)
        if not ctypes.windll.kernel32.SetThreadExecutionState(flags):
            raise RuntimeError('无法设置保持唤醒')
        self.awake_until = time.monotonic()+self.awake_minutes.value()*60
        self.tick()

    def awake_stop(self):
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        self.awake_until = 0
        if hasattr(self,'awake_status'):
            self.awake_status.setText('未启用')

    def build_topmost(self):
        l = self.section('窗口置顶','启用后，切到目标窗口按 Ctrl+Alt+T；再次按下取消置顶')
        self.topmost_on = CheckBox('启用全局快捷键 Ctrl+Alt+T')
        l.addWidget(self.topmost_on)
        self.topmost_on.toggled.connect(self.topmost_toggle)
        self.button('显示 / 隐藏性能悬浮窗',lambda:self.window().toggle_floating(),l)

    def topmost_toggle(self,on):
        try:
            self.hotkey.enable(on)
        except Exception as exc:
            self.topmost_on.blockSignals(True)
            self.topmost_on.setChecked(False)
            self.topmost_on.blockSignals(False)
            self._error(str(exc))

    def build_audio(self):
        l = self.section('音频输出','切换默认播放设备，包含系统、媒体和通信角色')
        self.audio_select = ComboBox()
        l.addWidget(self.audio_select)
        self.audio_rows = []
        self.audio_refresh = self.button('刷新设备',self.audio_load,l)
        self.audio_switch = self.button('切换输出',self.audio_apply,l)
        self.audio_load()

    def audio_load(self):
        def done(rows):
            self.audio_rows = rows
            self.audio_select.clear()
            for r in rows:
                self.audio_select.addItem(r['name']+('（当前）' if r['default'] else ''))
            self.audio_select.setCurrentIndex(next((i for i,r in enumerate(rows) if r['default']),0))
        self.run(windows_tools.audio_devices,done,self.audio_refresh)

    def audio_apply(self):
        i = self.audio_select.currentIndex()
        if 0<=i<len(self.audio_rows):
            device_id = self.audio_rows[i]['id']
            self.run(lambda:windows_tools.set_audio(device_id),lambda _:self.audio_load(),self.audio_switch)

    def build_reminder(self):
        l = self.section('倒计时与休息提醒','程序退出后不再计时；开启重复可作为休息提醒')
        self.reminder_minutes = self.spin(l,'倒计时分钟',1,1440,25)
        self.reminder_repeat = CheckBox('重复提醒')
        l.addWidget(self.reminder_repeat)
        self.reminder_text = self.edit(l,'提醒内容','该休息一下了')
        self.reminder_status = BodyLabel('尚未开始')
        l.addWidget(self.reminder_status)
        self.button('开始计时',self.reminder_start,l)
        self.button('停止计时',self.reminder_stop,l)

    def reminder_start(self):
        self.remind_until = time.monotonic()+self.reminder_minutes.value()*60
        self.remind_repeat = self.reminder_minutes.value()*60 if self.reminder_repeat.isChecked() else 0
        self.tick()

    def reminder_stop(self):
        self.remind_until = 0
        self.reminder_status.setText('已停止')

    def tick(self):
        now = time.monotonic()
        if self.awake_until:
            if now>=self.awake_until:
                self.awake_stop()
            else:
                self.awake_status.setText(f'保持唤醒中，剩余 {int(self.awake_until-now)//60} 分 {int(self.awake_until-now)%60} 秒')
        if self.remind_until:
            left = max(0,int(self.remind_until-now))
            self.reminder_status.setText(f'剩余 {left//60:02d}:{left%60:02d}')
            if now>=self.remind_until:
                text = self.reminder_text.text() or '倒计时结束'
                host = self.window()
                if getattr(host,'tray',None):
                    host.tray.showMessage('Nebula Monitor · 提醒',text)
                notify(self,'info','计时提醒',text,duration=10000)
                self.remind_until = now+self.remind_repeat if self.remind_repeat else 0
                if not self.remind_until:
                    self.reminder_status.setText('计时完成')

    def build_owners(self):
        l = self.section('文件占用查询','查询 Windows Restart Manager 能识别的占用进程；不强制解锁或结束进程')
        self.owner_path = self.edit(l,'选择被占用的文件')
        self.button('选择文件',lambda:self.pick_file(self.owner_path),l)
        self.owner_table = table(['PID','程序','服务'],300)
        l.addWidget(self.owner_table)
        self.owner_btn = self.button('查询占用',self.owner_run,l)

    def owner_run(self):
        path = self.owner_path.text()
        if not os.path.isfile(path):
            self.status.setText('请选择有效文件')
            return
        def done(rows):
            fill(self.owner_table,rows)
            self.status.setText(f'发现 {len(rows)} 个占用进程' if rows else '未发现可识别的占用进程；驱动或内核占用可能无法列出')
        self.run(lambda:windows_tools.file_owners(path),done,self.owner_btn)

    def build_image(self):
        l = self.section('图片处理','批量输出为 PNG，不覆盖原文件；输出不保留 EXIF 拍摄信息')
        self.image_paths = []
        self.button('选择图片',self.image_choose,l)
        self.image_label = BodyLabel('尚未选择图片')
        l.addWidget(self.image_label)
        self.image_rotation = ComboBox()
        self.image_rotation.addItems(['不旋转','顺时针 90°','旋转 180°','逆时针 90°'])
        l.addWidget(self.image_rotation)
        self.crop_x = self.spin(l,'裁剪左侧 X',0,100000,0)
        self.crop_y = self.spin(l,'裁剪顶部 Y',0,100000,0)
        self.crop_w = self.spin(l,'裁剪宽度（0 为不裁剪）',0,100000,0)
        self.crop_h = self.spin(l,'裁剪高度（0 为不裁剪）',0,100000,0)
        self.watermark = self.edit(l,'可选：右下角文字水印')
        self.image_btn = self.button('选择输出目录并处理',self.image_run,l)

    def image_choose(self):
        paths,_ = QFileDialog.getOpenFileNames(self,'选择图片','','图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)')
        if paths:
            self.image_paths = paths
            self.image_label.setText(f'已选择 {len(paths)} 张图片')

    def image_run(self):
        if not self.image_paths:
            self.status.setText('请先选择图片')
            return
        dest = QFileDialog.getExistingDirectory(self,'选择输出目录')
        if not dest:
            return
        from core.image_processing import process_images
        options = dict(rotation=[0,-90,180,90][self.image_rotation.currentIndex()],crop=(self.crop_x.value(),self.crop_y.value(),self.crop_w.value(),self.crop_h.value()),watermark=self.watermark.text())
        paths = list(self.image_paths)
        self.run(lambda:process_images(paths,dest,**options),lambda rows:self.status.setText('\n'.join(rows)),self.image_btn)

    def build_update(self):
        l = self.section('版本更新',f'当前版本 {updates.VERSION}；点击检查时连接 GitHub，仅打开官方 Release 页面下载')
        self.update_output = self.output(l)
        self.release_url = ''
        self.update_btn = self.button('检查更新',self.update_run,l)
        self.update_open = self.button('打开发布页面',lambda:QDesktopServices.openUrl(QUrl(self.release_url)),l)
        self.update_open.setEnabled(False)

    def update_run(self):
        def done(data):
            self.release_url = data['url']
            self.update_open.setEnabled(bool(data['url']))
            self.update_output.setPlainText(('发现新版本：' if data['new'] else '最新发布：')+data['tag']+'\n\n'+data['body'])
        self.run(updates.check_release,done,self.update_btn)

    def shutdown(self):
        self.timer.stop()
        self.awake_stop()
        self.hotkey.shutdown()
        if hasattr(self,'picker'):
            self.picker.close()
