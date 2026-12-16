"""RecoverX application entry point."""

import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

APP_NAME = "RecoverX"


def main():
    if sys.platform != "darwin":
        print("RecoverX currently supports macOS only.")
        sys.exit(1)
    from .imaging import cancel_all_jobs
    from .recovery import cancel_all_recovery_jobs
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont(".AppleSystemUIFont", 13))
    app.aboutToQuit.connect(cancel_all_jobs)
    app.aboutToQuit.connect(cancel_all_recovery_jobs)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
