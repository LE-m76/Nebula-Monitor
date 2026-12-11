from qfluentwidgets import MessageBox
from core.windows_tools import startup_entries, toggle_startup
from ui.feature_base import FeaturePage, table, fill


class StartupPage(FeaturePage):
    def __init__(self,parent=None):
        super().__init__('startup','启动项','管理注册表 Run 启动项；本工具禁用的项目可以恢复，所有用户项目可能需要管理员权限',parent)
        self.refresh_btn = self.button('刷新',self.refresh)
        self.toggle_btn = self.button('禁用 / 恢复所选项',self.toggle)
        c = self.card('开机启动项','不包含计划任务、服务或启动文件夹中的快捷方式')
        self.table = table(['名称','范围','状态','启动命令'],450)
        c.body.addWidget(self.table)
        self.rows = []

    def showEvent(self,e):
        super().showEvent(e)
        self.refresh()

    def refresh(self):
        if self.refresh_btn.isEnabled():
            self.run(startup_entries,self.loaded,self.refresh_btn)

    def loaded(self,rows):
        self.rows = rows
        fill(self.table,[[r['name'],r['scope'],'已禁用' if r['disabled'] else '已启用',r['command']] for r in rows])
        self.status.setText(f'共 {len(rows)} 个启动项')

    def toggle(self):
        i = self.table.currentRow()
        if not 0 <= i < len(self.rows):
            self.status.setText('请先选择启动项')
            return
        row = self.rows[i]
        verb = '恢复' if row['disabled'] else '禁用'
        box = MessageBox(verb+'启动项',f'确定{verb}“{row["name"]}”？\n{row["command"]}',self.window())
        if box.exec():
            self.run(lambda:toggle_startup(row),lambda _:self.refresh(),self.toggle_btn)
