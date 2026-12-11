"""乐游指纹浏览器 (LYPOWER) 主程序入口"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from lypower import APP_NAME_CN, APP_NAME_EN
from lypower.config import ensure_dirs
from lypower.ui.main_window import MainWindow


def main() -> int:
    ensure_dirs()
    # Windows 任务栏独立图标 AppUserModelID
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LYPOWER.FingerprintBrowser.1.0")
    except Exception:
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME_EN)
    app.setFont(QFont("Microsoft YaHei UI", 10))

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
