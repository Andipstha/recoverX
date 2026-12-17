"""RecoverX application entry point."""

import os
import sys
from pathlib import Path

APP_NAME = "RecoverX"


def _find_icon_path() -> str:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", "RecoverX.png"))
    candidates.append(str(Path(__file__).resolve().parents[1] / "packaging" / "assets" / "RecoverX.png"))
    for p in candidates:
        if os.path.isfile(p):
            return p
    return ""


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--imaging-helper":
        from . import imaging_helper
        sys.exit(imaging_helper.main(sys.argv[2:]))

    if sys.platform not in ("darwin", "win32"):
        print("RecoverX supports macOS and Windows.")
        sys.exit(1)

    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication

    from .imaging import cancel_all_jobs
    from .platform import default_ui_font_family, is_macos
    from .recovery import cancel_all_recovery_jobs
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont(default_ui_font_family(), 13 if is_macos() else 10))
    icon_path = _find_icon_path()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))
    app.aboutToQuit.connect(cancel_all_jobs)
    app.aboutToQuit.connect(cancel_all_recovery_jobs)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
