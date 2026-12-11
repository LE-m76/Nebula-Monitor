# PyInstaller 打包配置：Nebula Monitor
# 打包命令：pyinstaller nebula-monitor.spec

# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['app.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('assets/app.ico', 'assets'),
        ('assets/app.png', 'assets'),
    ],
    hiddenimports=[
        'ui.main_window',
        'ui.overview_page',
        'ui.process_page',
        'ui.clean_page',
        'ui.optimize_page',
        'ui.tools_page',
        'ui.settings_page',
        'ui.theme',
        'ui.widgets.radial_gauge',
        'ui.widgets.sparkline',
        'ui.widgets.donut_chart',
        'ui.widgets.core_bars',
        'ui.widgets.components',
        'ui.widgets.icons',
        'ui.widgets.toggle',
        'ui.widgets.check',
        'workers.poller',
        'core.sys_stats',
        'core.gpu_stats',
        'core.memory_cleaner',
        'core.disk_cleaner',
        'core.processes',
        'core.config',
        'core.optimizer',
        'core.image_convert',
        'pynvml',
        'PIL.Image',
        'PIL.ImageOps',
        'PIL.PngImagePlugin',
        'PIL.JpegImagePlugin',
        'PIL.WebPImagePlugin',
        'PIL.BmpImagePlugin',
        'PIL.TiffImagePlugin',
        'PIL.GifImagePlugin',
        'PIL.IcoImagePlugin',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineQuick', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets',
        'PySide6.Qt3DCore', 'PySide6.QtCharts', 'PySide6.QtDataVisualization',
        'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets',
        'PySide6.QtQuickControls2', 'PySide6.QtSql', 'PySide6.QtTest',
        'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets',
        'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets',
        'PySide6.QtNetworkAuth', 'PySide6.QtDBus', 'PySide6.QtDesigner',
        'PySide6.QtHelp', 'PySide6.QtUiTools', 'PySide6.QtSvgWidgets',
        'PySide6.QtBluetooth', 'PySide6.QtPositioning', 'PySide6.QtSerialPort',
        'tkinter', 'unittest', 'pydoc', 'doctest', 'pytest',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='Nebula Monitor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # GUI 程序，不显示黑控制台
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/app.ico',  # 原创应用图标
)
