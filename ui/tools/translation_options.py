"""翻译页的服务配置和语言包入口。"""
from PySide6.QtWidgets import QFileDialog, QHBoxLayout
from qfluentwidgets import (BodyLabel, CaptionLabel, LineEdit, MessageBoxBase,
                            PasswordLineEdit, PushButton, SubtitleLabel)

from core.offline_translation import PACKS, installed
from core.translation import libre_base


class ServiceDialog(MessageBoxBase):
    def __init__(self, parent, endpoint, key):
        super().__init__(parent)
        self.widget.setMinimumWidth(min(472, parent.width() - 48))
        self.viewLayout.addWidget(SubtitleLabel("LibreTranslate 服务"))
        self.viewLayout.addWidget(BodyLabel("服务地址"))
        self.address = LineEdit()
        self.address.setText(endpoint)
        self.address.setPlaceholderText("http://127.0.0.1:5000")
        self.viewLayout.addWidget(self.address)
        self.viewLayout.addWidget(BodyLabel("API 密钥（可选，仅当前会话有效）"))
        self.secret = PasswordLineEdit()
        self.secret.setText(key)
        self.secret.setPlaceholderText("无密钥的自建服务可留空")
        self.address.textEdited.connect(lambda *_: self.secret.clear())
        self.viewLayout.addWidget(self.secret)
        self.note = CaptionLabel("翻译时会向该地址提交原文。远程服务请使用 HTTPS。")
        self.note.setWordWrap(True)
        self.viewLayout.addWidget(self.note)
        self.yesButton.setText("保存")
        self.cancelButton.setText("取消")

    def validate(self):
        try:
            self.endpoint = libre_base(self.address.text())
        except ValueError as exc:
            self.note.setText(str(exc))
            self.address.setFocus()
            return False
        return True


class PacksDialog(MessageBoxBase):
    def __init__(self, parent):
        super().__init__(parent)
        self.widget.setMinimumWidth(min(460, parent.width() - 48))
        self.choice = None
        self.viewLayout.addWidget(SubtitleLabel("本机语言包"))
        self.viewLayout.addWidget(CaptionLabel("Argos Translate 1.9  ·  OPUS-MT  ·  按翻译方向安装"))
        for pair, (title, _) in PACKS.items():
            row = QHBoxLayout()
            row.addWidget(BodyLabel(title))
            row.addStretch()
            if installed(pair):
                row.addWidget(CaptionLabel("已安装"))
            else:
                local = PushButton("导入文件")
                local.clicked.connect(lambda _, p=pair: self._select(p, True))
                row.addWidget(local)
                download = PushButton("下载约 70 MB")
                download.clicked.connect(lambda _, p=pair: self._select(p, False))
                row.addWidget(download)
            self.viewLayout.addLayout(row)
        note = CaptionLabel("下载来源为 argos-net.com。也可导入官方 .argosmodel 文件，安装前会校验 SHA-256。")
        note.setWordWrap(True)
        self.viewLayout.addWidget(note)
        self.yesButton.hide()
        self.cancelButton.setText("关闭")

    def _select(self, pair, local):
        path = None
        if local:
            path, _ = QFileDialog.getOpenFileName(self, "选择语言包", "",
                                                  f"语言包 (translate-{pair}-1_9.argosmodel)")
            if not path:
                return
        self.choice = (pair, path)
        self.accept()
