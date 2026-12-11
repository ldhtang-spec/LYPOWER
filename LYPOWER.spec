# -*- mode: python ; coding: utf-8 -*-
"""乐游指纹浏览器 (LYPOWER) 极简高性能打包配置（非单文件、无 _internal 目录、无命令行黑框）"""

from pathlib import Path

block_cipher = None

# 排除本项目完全用不到的重型模块，大幅降低体积与启动内存占用
EXCLUDES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtSpatialAudio",
    "PySide6.QtCharts",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtDataVisualization",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtNetwork",
    "PySide6.QtNetworkAuth",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "PySide6.QtDBus",
    "tkinter",
    "_tkinter",
    "PIL",
    "Pillow",
    "fitz",
    "pymupdf",
    "reportlab",
    "frida",
    "cryptography",
    "fontTools",
    "pygments",
    "Pygments",
    "prompt_toolkit",
    "unittest",
    "pydoc",
    "doctest",
    "setuptools",
    "pkg_resources",
    "distutils",
    "pip",
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=[],
    hiddenimports=[
        "socks",
        "websockets.sync.client",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
    optimize=1,
)

# 过滤掉 PySide6 默认带入但 QtWidgets 桌面端完全用不到的重型 DLL / 插件 / 多国语言包
DROP_BINARY_SUBSTRINGS = (
    "opengl32sw.dll",
    "d3dcompiler_47.dll",
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt6webengine",
    "qt6multimedia",
    "qt6network",
    "qt6sql",
    "qt6opengl",
    "qt6svg",
    "qt6virtualkeyboard",
    "qt6printsupport",
    "qt6designer",
    "qt6help",
    "qt6charts",
    "qt6graphs",
    "qt63d",
    "qt6shadertools",
    "qt6positioning",
    "qt6sensors",
    "qt6bluetooth",
    "qt6websockets",
    "qt6webchannel",
    "qsvgicon.dll",
    "qsvg.dll",
    "qjpeg.dll",
    "qgif.dll",
    "qtiff.dll",
    "qwebp.dll",
    "qpdf.dll",
    "qminimal.dll",
    "qoffscreen.dll",
    "qdirect2d.dll",
)

DROP_DATA_SUBSTRINGS = (
    "translations\\",
    "translations/",
    "qml\\",
    "qml/",
)

a.binaries = [
    b for b in a.binaries
    if not any(s in b[0].lower() for s in DROP_BINARY_SUBSTRINGS)
]
a.datas = [
    d for d in a.datas
    if not any(s in d[0].lower() for s in DROP_DATA_SUBSTRINGS)
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LYPOWER",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,             # 无命令行黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/lypower.ico",
    contents_directory=".",    # 关键：不生成 _internal 文件夹，全部平铺在同一目录
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LYPOWER",
)
