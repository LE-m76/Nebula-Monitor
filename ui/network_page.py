from PySide6.QtCore import QTimer
from qfluentwidgets import ComboBox, SearchLineEdit, CaptionLabel
from core.network import NetworkSampler, connections
from core.sys_stats import fmt_bytes, fmt_rate
from ui.feature_base import FeaturePage, table, fill
from ui.widgets.sparkline import HistoryChart


class NetworkPage(FeaturePage):
    def __init__(self,parent=None):
        super().__init__('network','网络','各网卡实时流量与网络连接；累计流量从本页首次采集开始计算',parent)
        self.sampler = NetworkSampler()
        self.rows, self.links = [], []
        self.select = ComboBox()
        self.select.addItem('全部网卡')
        self.select.currentIndexChanged.connect(self._adapter_changed)
        self.actions.addWidget(self.select)
        self.refresh_btn = self.button('刷新连接',self.refresh_connections)
        c = self.card('实时吞吐')
        self.summary = CaptionLabel('正在建立采样基线…')
        self.summary.setWordWrap(True)
        c.body.addWidget(self.summary)
        self.chart = HistoryChart(y_max=None,axis_labels=True,formatter=fmt_rate,min_auto=1024)
        self.chart.setMinimumHeight(180)
        self.chart.add_series('下载','CHART_NET_DOWN')
        self.chart.add_series('上传','CHART_NET_UP')
        c.body.addWidget(self.chart)
        c = self.card('网络适配器','实时速率 / 本页累计流量')
        self.adapters = table(['网卡','状态','下载','上传','已接收','已发送','IP 地址'],240)
        c.body.addWidget(self.adapters)
        c = self.card('网络连接','双击连接可查看所属进程')
        self.search = SearchLineEdit()
        self.search.setPlaceholderText('搜索程序、PID、IP 或端口')
        self.search.textChanged.connect(self._filter)
        c.body.addWidget(self.search)
        self.connections = table(['进程','PID','协议','本地地址','远端地址','状态'])
        c.body.addWidget(self.connections)
        self.connections.cellDoubleClicked.connect(self._goto_process)
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self.refresh)
        self.connection_timer = QTimer(self)
        self.connection_timer.setInterval(10000)
        self.connection_timer.timeout.connect(self.refresh_connections)

    def showEvent(self,e):
        super().showEvent(e)
        self.refresh()
        self.refresh_connections()
        self.timer.start()
        self.connection_timer.start()

    def hideEvent(self,e):
        self.timer.stop()
        self.connection_timer.stop()
        super().hideEvent(e)

    def refresh(self):
        if any(getattr(w,'_network_sample',False) for w in self._tasks):
            return
        w = self.run(self.sampler.sample,self._show_adapters)
        w._network_sample = True

    def _show_adapters(self,rows):
        self.rows = rows
        names = ['全部网卡']+[r['name'] for r in rows]
        if names != [self.select.itemText(i) for i in range(self.select.count())]:
            current = self.select.currentText()
            self.select.blockSignals(True)
            self.select.clear()
            self.select.addItems(names)
            self.select.setCurrentIndex(max(0,self.select.findText(current)))
            self.select.blockSignals(False)
        fill(self.adapters,[[r['name'],'已连接' if r['active'] else '未连接',fmt_rate(r['down']),fmt_rate(r['up']),
                            fmt_bytes(r['received']),fmt_bytes(r['sent']),r['addresses'] or '—'] for r in rows])
        selected = self._selected()
        down,up = sum(r['down'] for r in selected),sum(r['up'] for r in selected)
        self.summary.setText(f'下载 {fmt_rate(down)}　 上传 {fmt_rate(up)}　 接收 {fmt_bytes(sum(r["received"] for r in selected))}　 发送 {fmt_bytes(sum(r["sent"] for r in selected))}')
        self.chart.push_values(down,up)

    def _selected(self):
        return [r for r in self.rows if self.select.currentIndex()==0 or r['name']==self.select.currentText()]

    def _adapter_changed(self):
        for s in self.chart._series:
            s.data.clear()
        self.chart.update()

    def refresh_connections(self):
        if not self.refresh_btn.isEnabled():
            return
        self.run(connections,self._show_connections,self.refresh_btn)

    def _show_connections(self,rows):
        self.links = rows
        self.status.setText(f'已读取 {len(rows)} 条网络连接')
        self._filter()

    def _filter(self,*_):
        term = self.search.text().casefold()
        self.filtered = [r for r in self.links if term in ' '.join(r).casefold()]
        fill(self.connections,self.filtered)

    def _goto_process(self,row,column):
        if not 0 <= row < len(self.filtered):
            return
        host = self.window()
        host.goto('process')
        p = host.page('process')
        if p and hasattr(p,'search'):
            p.search.setText(self.filtered[row][1])
