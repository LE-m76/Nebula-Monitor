from datetime import datetime
from PySide6.QtWidgets import QFileDialog
from qfluentwidgets import ComboBox
from core import records
from core.sys_stats import fmt_bytes, fmt_rate
from ui.feature_base import FeaturePage, table, fill
from ui.widgets.sparkline import HistoryChart


class HistoryPage(FeaturePage):
    def __init__(self,parent=None):
        super().__init__('history','历史记录','性能数据每 15 秒记录一次，保留 7 天；清理记录保留最近 1000 次',parent)
        self.hours = ComboBox()
        self.hours.addItems(['最近 1 小时','最近 24 小时','最近 7 天'])
        self.hours.currentIndexChanged.connect(self.refresh)
        self.actions.addWidget(self.hours)
        self.refresh_btn = self.button('刷新',self.refresh)
        self.export_btn = self.button('导出性能 CSV',self.export)
        c = self.card('性能变化')
        self.chart = HistoryChart(capacity=180,y_max=100,axis_labels=True)
        self.chart.add_series('CPU','CHART_CPU')
        self.chart.add_series('内存','CHART_MEM')
        self.chart.setMinimumHeight(200)
        c.body.addWidget(self.chart)
        self.performance = table(['时间','CPU','内存','GPU','上传','下载'],240)
        c.body.addWidget(self.performance)
        c = self.card('清理记录')
        self.clean = table(['时间','类型','释放空间','结果详情'],240)
        c.body.addWidget(self.clean)
        self.rows = []

    def showEvent(self,e):
        super().showEvent(e)
        self.refresh()

    def refresh(self,*_):
        if not hasattr(self,'refresh_btn') or not self.refresh_btn.isEnabled():
            return
        hours = [1,24,168][self.hours.currentIndex()]
        self.run(lambda:(records.samples(hours),records.cleanings()),self._loaded,self.refresh_btn)

    def _loaded(self,result):
        self.rows,cleanings = result
        for series in self.chart._series:
            series.data.clear()
        # Preserve peaks in broad windows, at most 180 bins.
        step = max(1,(len(self.rows)+179)//180)
        for i in range(0,len(self.rows),step):
            batch = self.rows[i:i+step]
            self.chart.push_values(max(r[1] for r in batch),max(r[2] for r in batch))
        stamp = lambda t:datetime.fromtimestamp(t).strftime('%m-%d %H:%M:%S')
        fill(self.performance,[[stamp(r[0]),f'{r[1]:.1f}%',f'{r[2]:.1f}%',
                                f'{r[3]:.1f}%' if r[3] is not None else '—',fmt_rate(r[4]),fmt_rate(r[5])]
                               for r in self.rows[-300:][::-1]])
        import json
        def describe(text):
            try:
                data = json.loads(text)
            except ValueError:
                return text
            parts = []
            if 'removed_files' in data:
                parts.append(f'删除 {data["removed_files"]} 项')
            if data.get('skipped_files',data.get('skipped',0)):
                parts.append(f'跳过 {data.get("skipped_files",data.get("skipped",0))} 项')
            for name,ok in data.get('areas',{}).items():
                parts.append(name+('成功' if ok else '未完成'))
            parts.extend(str(e) for e in data.get('errors',[]))
            if not data.get('is_admin',True):
                parts.append('非管理员运行')
            return '；'.join(parts) or '已完成'
        fill(self.clean,[[stamp(r[0]),r[1],fmt_bytes(r[2]),describe(r[3])] for r in cleanings])
        self.status.setText(f'共 {len(self.rows):,} 条性能记录；表格展示最近 300 条，导出包含所选时段全部记录')
        self.chart.update()

    def export(self):
        path,_ = QFileDialog.getSaveFileName(self,'导出性能记录','performance.csv','CSV (*.csv)')
        if path:
            rows = [[datetime.fromtimestamp(r[0]).isoformat(timespec='seconds'),*r[1:]] for r in self.rows]
            self.run(lambda:records.export_csv(path,['时间','CPU %','内存 %','GPU %','上传 B/s','下载 B/s'],rows),
                     lambda _:self.status.setText('已导出：'+path),self.export_btn)
