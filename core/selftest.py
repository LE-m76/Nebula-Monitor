"""Explicit packaged diagnostic mode; never modifies real user settings."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def _test_paste(app, panel, settle):
    """在离屏剪贴板上验证实际 Windows 识别路径，不向翻译服务发请求。"""
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QFont, QImage, QKeyEvent, QPainter
    assert app.platformName() == "offscreen"
    image = QImage(560, 120, QImage.Format_ARGB32)
    image.fill(Qt.white)
    with QPainter(image) as painter:
        painter.setFont(QFont("Arial", 31))
        painter.drawText(30, 72, "Nebula 123")
    app.clipboard().setImage(image)
    try:
        app.sendEvent(panel.input, QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.ControlModifier))
        deadline = time.monotonic() + 25
        while panel._operation and time.monotonic() < deadline:
            settle(.05)
        if "123" not in panel.input.toPlainText():
            raise RuntimeError(panel.status.text())
        if hasattr(panel, "run_btn"):
            assert panel.run_btn.isEnabled() and panel.output.document().isEmpty()
        else:
            assert panel.copy_btn.isEnabled()
    finally:
        app.clipboard().clear()


def run(destination):
    os.environ['QT_QPA_PLATFORM']='offscreen'
    os.environ['QT_QPA_FONTDIR']=os.path.join(os.environ.get('WINDIR',r'C:\Windows'),'Fonts')
    scratch=tempfile.TemporaryDirectory(prefix='nebula-package-test-')
    os.environ['APPDATA']=scratch.name
    download_test = "--test-pack-download" in sys.argv
    if download_test:
        os.environ["LOCALAPPDATA"] = scratch.name
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow,PAGES
    from PySide6.QtCore import QEvent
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
        try:
            from core.device_catalog import CATALOG
            from core.device_photos import _model, download_gallery
            from core.safe_delete import delete_verified
            assert callable(delete_verified) and callable(download_gallery)
            assert len(CATALOG) == 34
            assert _model("VGN V98 Pro V3 BT2") in CATALOG and _model("MX Master 3S") in CATALOG
            report["device_photo_models"] = len(CATALOG)
        except Exception as exc:
            report["errors"].append(f"设备图库或清理模块: {exc!r}")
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
        settle(.35)
        for key, tool in hub.tools.items():
            name = tool[1]
            try:
                hub.open_tool(key)
                settle()
                if key in ("translate", "ocr"):
                    _test_paste(app, hub.current_panel, settle)
                    report["clipboard_ocr" if key == "translate" else "local_ocr"] = True
                    if key == "translate":
                        from core.offline_translation import installed
                        if download_test:
                            from core.offline_translation import install
                            install("en_zh")
                            report["pack_download"] = installed("en_zh")
                        if installed("en_zh"):
                            panel = hub.current_panel
                            panel.engine.setCurrentIndex(panel.engine.findData("offline"))
                            panel.input.setPlainText("The network connection is stable.")
                            panel.run_btn.click()
                            deadline = time.monotonic() + 30
                            while panel._operation and time.monotonic() < deadline:
                                settle(.05)
                            if "网络" not in panel.output.toPlainText():
                                raise RuntimeError(panel.status.text())
                            report["offline_translation"] = True
                    win.grab().save(str(destination / f"{key}.png"))
                elif key == "clipboard":
                    panel = hub.current_panel
                    assert app.platformName() == "offscreen"
                    assert not panel.history.enabled
                    app.clipboard().setText("Nebula test")
                    panel.capture.click()
                    assert panel.text.toPlainText() == "Nebula test"
                    panel.history.clear()
                    app.clipboard().clear()
                    report["clipboard"] = True
                report['tools'].append(name)
            except Exception as exc:
                report['errors'].append(f'{name}: {exc}')
        try:
            from ui.update_dialog import UpdateDialog
            from core import updates
            win.goto("settings")
            settle(.35)
            check_release = updates.check_release
            try:
                updates.check_release = lambda: dict(tag="v9.9.9", body="自检更新说明",
                                                     url=updates.RELEASE_ROOT, new=True, asset=None)
                dialog = UpdateDialog(win)
                dialog.open()
                deadline = time.monotonic() + 8
                while (not dialog.details or dialog.worker) and time.monotonic() < deadline:
                    settle(.1)
                settle(.25)
                assert dialog.details and dialog.details["tag"] == "v9.9.9"
                assert win.stackedWidget.currentWidget().objectName() == "settings"
                win.grab().save(str(destination / "update-dialog.png"))
                report["update_dialog"] = True
            finally:
                updates.check_release = check_release
                dialog.done(0) if "dialog" in locals() else None
        except Exception as exc:
            report["errors"].append(f"更新弹窗: {exc}")
    finally:
        win._quit()
        deadline = time.monotonic() + 85
        while not win._quitting and time.monotonic() < deadline:
            settle(.1)
        if not win._quitting:
            report['errors'].append('worker timeout')
        else:
            win.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
        (destination/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return 1 if report['errors'] else 0
