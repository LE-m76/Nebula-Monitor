"""Offscreen feature flow checks, isolated from user settings and OS writes."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as NS
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QPA_FONTDIR'] = os.path.join(os.environ.get('WINDIR',r'C:\Windows'),'Fonts')
scratch = tempfile.TemporaryDirectory(prefix='nebula-ui-')
os.environ['APPDATA'] = scratch.name
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from qfluentwidgets import setTheme,Theme
from ui.main_window import MainWindow,PAGES
from ui.feature_base import FeaturePage
from ui.feature_base import DetailCard
from ui.update_dialog import UpdateDialog

errors = []


def report_exception(kind, value, traceback):
    errors.append(str(value))
    sys.__excepthook__(kind, value, traceback)


sys.excepthook = report_exception
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
win = MainWindow()
win.setMicaEffectEnabled(False)
win.poller.stop(); win.poller.wait(3000)
win.show()
output = Path(sys.argv[1]) if len(sys.argv)>1 else Path(scratch.name)/'shots'
output.mkdir(parents=True,exist_ok=True)


def settle(seconds=.15):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        app.processEvents()
        time.sleep(.01)

settle()
work_area = win.screen().availableGeometry()
assert work_area.contains(win.geometry()), (work_area, win.geometry())
assert win.width() == min(1240, work_area.width()-32), win.geometry()


def check_converter_layout(width, stacked):
    win.resize(width, 620)
    win.goto('tools')
    settle(.35)
    hub = win.page('tools')
    hub.open_tool("convert")
    settle(.35)
    converter = hub.current_panel
    source = converter.source_card.geometry()
    options = converter.options_card.geometry()
    if stacked:
        assert options.top() > source.bottom() and options.width() == source.width()
    else:
        assert options.left() > source.right() and options.top() == source.top()
    assert hub.horizontalScrollBar().maximum() == 0
    assert hub.verticalScrollBar().maximum() > 0
    hub.verticalScrollBar().setValue(hub.verticalScrollBar().maximum())
    settle()
    run_button = converter.run_btn
    position = run_button.mapTo(hub.viewport(), QPoint())
    assert hub.viewport().rect().contains(run_button.rect().translated(position))


with patch('ui.device_page.bluetooth_devices',return_value=[dict(name='测试蓝牙耳机',address='AA:BB:CC:DD:EE:FF',battery=72,connected=True)]):
    check_converter_layout(1240, stacked=False)
    check_converter_layout(960, stacked=True)
    for mode,theme in [('light',Theme.LIGHT),('dark',Theme.DARK)]:
        setTheme(theme)
        for width in (1000,1240):
            win.resize(width,820)
            for name,*_ in PAGES:
                win.goto(name)
                settle()
                if name in ('network','devices','history','storage','startup'):
                    win.grab().save(str(output/f'{name}_{mode}_{width}.png'))
            hub = win.page('tools')
            win.goto('tools')
            settle(.35)
            assert win.stackedWidget.currentWidget().objectName()=='tools'
            for i,key in enumerate(hub.tools):
                hub.open_tool(key)
                settle()
                win.grab().save(str(output/f'tool_{i}_{mode}_{width}.png'))
    win.goto('overview'); settle()
    overview = win.page('overview')
    QTest.mouseClick(overview.k_net.value,Qt.LeftButton)
    settle()
    assert win.stackedWidget.currentWidget().objectName()=='network','network card route failed'
    win.goto('overview'); settle()
    overview._routes[0].widget.setFocus()
    QTest.keyClick(overview.k_net,Qt.Key_Return)
    settle()
    assert win.stackedWidget.currentWidget().objectName()=='network','keyboard route failed'
    win.toggle_floating()
    win.floating.navigate.emit('network')
    assert win.stackedWidget.currentWidget().objectName()=='network'
    win.toggle_floating()
    assert win.floating_btn.text() == "性能浮窗"
    network = win.page('network')
    QTest.mouseClick(network.tabs.widget("tools"), Qt.LeftButton)
    settle(.35)
    assert network.tabs.currentRouteKey() == "tools"
    assert network.speed_btn.isVisible() and not network.adapters.isVisible()
    network.show_dns_results([("示例 DNS", "192.0.2.1", "192.0.2.2", 3, 12.0)])
    assert network.dns_table.item(0, 0).text() == "示例 DNS"
    win.grab().save(str(output / "network-tools.png"))
    win.goto("devices")
    settle(.4)
    device_page = win.page("devices")
    device_card = device_page.devices.itemAt(0).widget()
    with patch.object(device_page, "show_details") as detail:
        QTest.mouseClick(device_card, Qt.LeftButton, pos=QPoint(12, 12))
        assert detail.call_args.args[0]["battery"] == 72
    win.goto("settings")
    settle(.4)
    with patch("core.updates.check_release", return_value=dict(
            tag="v3.0.0", body="示例更新说明", url="https://github.com/LE-m76/Nebula-Monitor/releases/tag/v3.0.0",
            new=True, asset={"verified": True})):
        def inspect_update():
            dialog = win.findChild(UpdateDialog)
            try:
                assert dialog.details["tag"] == "v3.0.0"
                assert win.stackedWidget.currentWidget().objectName() == "settings"
                win.grab().save(str(output / "settings-update.png"))
            finally:
                dialog.done(0)
        QTimer.singleShot(350, inspect_update)
        win.page("settings").show_update_dialog()
    win.goto('tools')
    settle(.35)
    hub = win.page('tools')
    assert hub.current_panel is hub.catalog
    win.grab().save(str(output / "tools-catalog.png"))
    rename_card = next(card for card in hub.catalog.findChildren(DetailCard)
                       if card.title_label.text() == "批量重命名")
    QTest.keyClick(rename_card, Qt.Key_Return)
    assert hub.open_tool_key == "rename"
    assert hub.rename_table.columnCount()==2
    hub.back_btn.click()
    assert hub.current_panel is hub.catalog
    # Mock the tray only; test actual sustained-threshold and cooldown logic.
    tray = win.tray
    messages = []
    win.tray = NS(showMessage=lambda *args:messages.append(args))
    win.cfg.alert_enabled=True
    win.cfg.alert_duration=10
    win.cfg.alert_cooldown=300
    data = dict(cpu=NS(percent=99),mem=NS(percent=1),disks=[])
    for now in (100,105,110,115):
        with patch('ui.main_window.time.monotonic',return_value=now):
            win._check_alerts(data)
    assert len(messages)==1,'sustained threshold/cooldown failed'
    data['cpu'].percent=1
    with patch('ui.main_window.time.monotonic',return_value=116):
        win._check_alerts(data)
    assert 'cpu' not in win._alert_since
    win.tray=tray
    win.cfg.alert_enabled=False
    # Finish workers before closing to check QThread lifetime.
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        active=[w for p in win.findChildren(FeaturePage) for w in p._tasks if w.isRunning()]
        if not active:
            break
        settle(.1)
    assert not errors,errors
    hub.shutdown()
    win._quit()
    settle(.2)
print('FEATURE UI OK: initial geometry, converter reflow and scrolling, 11 pages, 12 tool panels, navigation and alerts')
