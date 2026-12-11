"""Explicit packaged diagnostic mode; never modifies real user settings."""
import json
import os
import tempfile
import time
from pathlib import Path


def run(destination):
    os.environ['QT_QPA_PLATFORM']='offscreen'
    os.environ['QT_QPA_FONTDIR']=os.path.join(os.environ.get('WINDIR',r'C:\Windows'),'Fonts')
    scratch=tempfile.TemporaryDirectory(prefix='nebula-package-test-')
    os.environ['APPDATA']=scratch.name
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import setTheme,Theme
    from ui.main_window import MainWindow,PAGES
    from ui.feature_base import FeaturePage
    from core.config import get_settings
    get_settings().theme_mode='light'
    app=QApplication([])
    win=MainWindow()
    win.setMicaEffectEnabled(False)
    win.poller.stop(); win.poller.wait(3000)
    win.show()
    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=True)
    report={'pages':[],'tools':[],'errors':[]}
    def settle(seconds=.15):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            app.processEvents()
            time.sleep(.01)
    try:
        for name,*_ in PAGES:
            try:
                win.goto(name)
                settle()
                report['pages'].append(name)
                win.grab().save(str(destination/(name+'.png')))
            except Exception as exc:
                report['errors'].append(f'{name}: {exc}')
        hub=win.page('tools')
        win.goto('tools')
        for i,name in enumerate(hub.names):
            try:
                hub.selector.setCurrentIndex(i)
                settle()
                report['tools'].append(name)
            except Exception as exc:
                report['errors'].append(f'{name}: {exc}')
        # Hardware workers have bounded deadlines; let them finish before Qt teardown.
        deadline=time.monotonic()+85
        while time.monotonic()<deadline:
            active=[w for p in win.findChildren(FeaturePage) for w in p._tasks if w.isRunning()]
            if not active:
                break
            settle(.1)
        report['errors'].extend('worker timeout' for w in active if w.isRunning())
    finally:
        (destination/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        hub=win.page('tools')
        if hub:
            hub.shutdown()
        win._quit()
        settle(.4)
    return 1 if report['errors'] else 0
