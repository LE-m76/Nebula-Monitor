"""全局快速跳转，按需创建目标页面。"""
from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QListWidgetItem
from qfluentwidgets import CaptionLabel, ListWidget, MessageBoxBase, SearchLineEdit, SegmentedWidget

from core.config import get_settings


_ALIASES = {
    "overview": "CPU GPU 内存 总览 性能 主页面",
    "process": "进程网速 任务管理器 PID 带宽",
    "network": "连接 网卡 流量 诊断 修复 DNS 优选 测速",
    "devices": "蓝牙 耳机 电量 bluetooth",
    "battery": "电量 续航 充电 健康",
    "hardware": "系统信息 配置 主板 显卡 显示器",
    "storage": "扫描 目录 硬盘 大文件",
    "history": "性能趋势 清理记录 导出 CSV",
    "startup": "开机自启",
    "clean": "释放内存 缓存 回收站",
    "optimize": "电源计划 Windows 更新策略",
    "settings": "深色 浅色 背景 主题 提醒 告警 检查更新",
}


class QuickJump(MessageBoxBase):
    """只索引元数据。用户确认后才构造目标页。"""

    def __init__(self, parent, pages):
        super().__init__(parent)
        from ui.utilities_page import TOOLS
        self.entries = [(key, icon, name, "页面", _ALIASES.get(key, ""))
                        for key, icon, name, _ in pages]
        self.entries.extend((key, icon, name, group, keywords)
                            for key, group, name, icon, _, keywords, _ in TOOLS)
        self.widget.setFixedWidth(min(544, parent.width() - 40))
        self.buttonGroup.hide()
        self.setClosableOnMaskClicked(True)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("搜索页面或工具")
        self.search.setAccessibleName("搜索页面或工具")
        self.search.installEventFilter(self)
        self.viewLayout.addWidget(self.search)
        self.scope = SegmentedWidget()
        for key, title in (("all", "全部"), ("pages", "页面"), ("tools", "工具"), ("starred", "收藏")):
            self.scope.addItem(key, title)
        self.scope.setCurrentItem("all")
        self.viewLayout.addWidget(self.scope)
        self.results = ListWidget()
        self.results.setIconSize(QSize(18, 18))
        self._max_height = max(90, min(parent.height() - 194, 320))
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewLayout.addWidget(self.results)
        self.hint = CaptionLabel()
        self.viewLayout.addWidget(self.hint)
        self.scope.currentItemChanged.connect(lambda *_: self._filter(self.search.text()))
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._choose)
        self.results.itemClicked.connect(self._choose)
        self.results.itemActivated.connect(self._choose)
        self.choice = None
        self._filter("")

    def showEvent(self, event):
        super().showEvent(event)
        self.search.setFocus()

    def _filter(self, value):
        terms = value.lower().split()
        self.results.clear()
        scope = self.scope.currentRouteKey()
        cfg = get_settings()
        entries = self.entries
        if scope == "starred":
            entries = [item for item in entries if item[0] in cfg.favorite_tools]
        elif scope in ("pages", "tools"):
            entries = [item for item in entries if (item[3] == "页面") == (scope == "pages")]
        matches = [entry for entry in entries
                   if all(word in " ".join((entry[0], *entry[2:])).lower() for word in terms)]
        if terms:
            matches.sort(key=lambda item: (not item[2].startswith(terms[0]), terms[0] not in item[2]))
        else:
            priority = cfg.favorite_tools + cfg.recent_tools
            matches.sort(key=lambda item: priority.index(item[0]) if item[0] in priority else len(priority))
        for key, icon, title, group, _ in matches:
            row = QListWidgetItem(icon.icon(), f"{title}    ·    {group}")
            row.setData(Qt.UserRole, key)
            self.results.addItem(row)
        self.results.setCurrentRow(0)
        self.results.setFixedHeight(min(self._max_height, max(1, len(matches)) * 40 + 4))
        self.results.setVisible(bool(matches))
        empty = "还没有收藏，在工具页点击星标添加" if scope == "starred" and not entries else "没有匹配项，试试其他关键词"
        self.hint.setText(f"{len(matches)} 项     ↑ ↓ 选择     Enter 打开     Esc 关闭" if matches else empty)

    def _choose(self, *_):
        current = self.results.currentItem()
        if current and self.choice is None:
            self.choice = current.data(Qt.UserRole)
            self.accept()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "search", None) and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Up, Qt.Key_Down):
                count = self.results.count()
                delta = 1 if event.key() == Qt.Key_Down else -1
                if count:
                    self.results.setCurrentRow((self.results.currentRow() + delta) % count)
                return True
            if event.key() == Qt.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(obj, event)
