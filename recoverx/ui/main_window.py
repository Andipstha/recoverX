"""Main RecoverX window."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import __version__
from ..disks import list_external_disks
from ..platform import find_tool, is_macos, open_path
from ..utils import human_size, open_in_terminal
from .about_dialog import (
    AboutDialog, BUY_ME_A_COFFEE_URL, BUY_ME_A_MOMO_URL, GITHUB_URL, WEBSITE_URL,
    ThirdPartyDialog, open_url,
)
from .browser_dialog import BrowserDialog
from .imaging_dialog import ImagingDialog
from .recovery_dialog import RecoveryDialog
from .styles import DARK_STYLE
from .widgets import (
    Card, DriveRow, EmptyState, KeyValueGrid, Pill, StepBadge, label, overline, set_role,
)


class DiskWorker(QThread):
    found = Signal(list)
    failed = Signal(str)

    def run(self):
        try:
            self.found.emit(list_external_disks())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class WorkflowStep(QWidget):
    def __init__(self, number, title, hint):
        super().__init__()
        self.setObjectName("transparent")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(12)
        self.badge = StepBadge(number)
        lay.addWidget(self.badge, 0, Qt.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title = label(title, "stepTitle")
        texts.addWidget(self.title)
        self.hint = label(hint, "small", wrap=True)
        texts.addWidget(self.hint)
        lay.addLayout(texts, 1)

    def set_state(self, state):
        self.badge.set_state(state)
        set_role(self.title, None if state == "pending" else state)


def _browse_row(line_edit, button):
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(line_edit, 1)
    row.addWidget(button)
    return row


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RecoverX")
        self.resize(1180, 790)
        self.setMinimumSize(980, 680)
        self.disks = []
        self.image_path = ""
        self.output_path = str(Path.home() / "Desktop" / "RecoverX-Recovered")
        desktop = Path.home() / "Desktop"
        self.image_folder = str(desktop if desktop.is_dir() else Path.home())
        self.photorec_path = None
        self.testdisk_path = None
        self.last_recovery = None
        self.browsed_recovery = False
        self.worker = None
        self.setStyleSheet(DARK_STYLE)
        self.build_ui()
        self.refresh_disks()
        self.check_engines()
        self.update_workflow()

    # ================================================================== UI
    def build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_sidebar())

        content = QWidget()
        content.setObjectName("transparent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(22)
        layout.addLayout(self._build_header())

        body = QHBoxLayout()
        body.setSpacing(20)
        body.addWidget(self._build_drives_card(), 5)
        body.addWidget(self._build_recovery_column(), 7)
        layout.addLayout(body, 1)
        outer.addWidget(content, 1)
        self._build_menus()

    def _build_menus(self):
        bar = self.menuBar()

        file_menu = bar.addMenu("&File")
        refresh_act = QAction("Refresh Drives", self)
        refresh_act.setShortcut(QKeySequence.Refresh)
        refresh_act.triggered.connect(self.refresh_disks)
        file_menu.addAction(refresh_act)

        choose_act = QAction("Choose Disk Image…", self)
        choose_act.setShortcut(QKeySequence.Open)
        choose_act.triggered.connect(self.choose_image)
        file_menu.addAction(choose_act)

        browse_act = QAction("Browse Recovered Files…", self)
        browse_act.setShortcut(QKeySequence("Ctrl+B"))
        browse_act.triggered.connect(self.open_browser_dialog)
        file_menu.addAction(browse_act)

        file_menu.addSeparator()
        quit_act = QAction("Quit RecoverX", self)
        quit_act.setShortcut(QKeySequence.Quit)
        quit_act.setMenuRole(QAction.QuitRole)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)

        help_menu = bar.addMenu("&Help")
        about_act = QAction("About RecoverX", self)
        about_act.setMenuRole(QAction.AboutRole)
        about_act.triggered.connect(self.open_about)
        help_menu.addAction(about_act)

        licenses_act = QAction("Third-Party Licenses…", self)
        licenses_act.triggered.connect(self.open_licenses)
        help_menu.addAction(licenses_act)

        help_menu.addSeparator()
        web_act = QAction("RecoverX Website", self)
        web_act.triggered.connect(lambda: open_url(WEBSITE_URL))
        help_menu.addAction(web_act)

        gh_act = QAction("GitHub Repository", self)
        gh_act.triggered.connect(lambda: open_url(GITHUB_URL))
        help_menu.addAction(gh_act)

        help_menu.addSeparator()
        coffee_act = QAction("Buy Me a Coffee", self)
        coffee_act.triggered.connect(lambda: open_url(BUY_ME_A_COFFEE_URL))
        help_menu.addAction(coffee_act)

        momo_act = QAction("Buy Me a Momo", self)
        momo_act.triggered.connect(lambda: open_url(BUY_ME_A_MOMO_URL))
        help_menu.addAction(momo_act)

    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(240)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(22, 26, 22, 22)
        side.setSpacing(0)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        brand_row.addWidget(label("◈  RecoverX", "brand"))
        brand_row.addStretch()
        brand_row.addWidget(Pill(f"v{__version__}"))
        side.addLayout(brand_row)
        side.addSpacing(34)

        side.addWidget(overline("Workflow"))
        side.addSpacing(10)
        self.steps = [
            WorkflowStep(1, "Select a drive", "Connect the SD card or external disk."),
            WorkflowStep(2, "Create disk image", "Copy every sector to a file on another drive."),
            WorkflowStep(3, "Recover files", "Run PhotoRec on the image, not the card."),
            WorkflowStep(4, "Browse & export", "Preview JPG/ARW files and export what you want."),
        ]
        for step in self.steps:
            side.addWidget(step)
        side.addStretch()

        safe = QFrame()
        safe.setObjectName("subcard")
        sl = QVBoxLayout(safe)
        sl.setContentsMargins(14, 13, 14, 13)
        sl.setSpacing(6)
        sl.addWidget(Pill("●  Safe workflow", "ok"))
        sl.addWidget(label(
            "Source disks are only opened read-only. RecoverX never runs TestDisk Write or scans a live card.",
            "small", wrap=True,
        ))
        side.addWidget(safe)
        side.addSpacing(10)

        about_btn = QPushButton("About && Support")
        about_btn.setObjectName("ghost")
        about_btn.setMinimumHeight(34)
        about_btn.setCursor(Qt.PointingHandCursor)
        about_btn.clicked.connect(self.open_about)
        side.addWidget(about_btn)
        return sidebar

    def _build_header(self):
        top = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(label("Recovery workspace", "heading"))
        titles.addWidget(label("Image external storage first, then recover files from the disk image.", "muted"))
        top.addLayout(titles, 1)
        self.status = Pill("●  Initializing", "info")
        top.addWidget(self.status, 0, Qt.AlignTop)
        return top

    def _build_drives_card(self):
        card = Card()
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(label("External drives", "cardTitle"))
        self.drive_count = Pill("0")
        head.addWidget(self.drive_count)
        head.addStretch()
        self.refresh_btn = QPushButton("↻  Refresh")
        self.refresh_btn.setObjectName("ghost")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh_disks)
        head.addWidget(self.refresh_btn)
        card.add_layout(head)

        self.drive_stack = QStackedWidget()
        self.disk_list = QListWidget()
        self.disk_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.disk_list.setCursor(Qt.PointingHandCursor)
        self.disk_list.currentRowChanged.connect(self.select_disk)
        self.drive_empty = EmptyState("⛁", "Looking for drives…", "")
        self.drive_stack.addWidget(self.drive_empty)
        self.drive_stack.addWidget(self.disk_list)
        card.add(self.drive_stack, 1)

        details = QFrame()
        details.setObjectName("subcard")
        dl = QVBoxLayout(details)
        dl.setContentsMargins(14, 13, 14, 13)
        dl.setSpacing(10)
        dl.addWidget(overline("Selected drive"))
        self.disk_grid = KeyValueGrid([
            ("Device", "—", True),
            ("Raw device", "—", True),
            ("Capacity", "—"),
            ("Write flag", "—"),
        ])
        dl.addWidget(self.disk_grid)
        card.add(details)

        self.image_btn = QPushButton("Create disk image…")
        self.image_btn.setObjectName("primary")
        self.image_btn.setCursor(Qt.PointingHandCursor)
        self.image_btn.setMinimumHeight(40)
        self.image_btn.setEnabled(False)
        self.image_btn.clicked.connect(self.open_imaging)
        card.add(self.image_btn)
        return card

    def _build_recovery_column(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        column = QWidget()
        column.setObjectName("transparent")
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)

        # Recovery source
        src = Card("Recovery source", "A sector-by-sector image created here, or an existing .img / .dd / .dmg file.")
        self.image_line = QLineEdit()
        self.image_line.setPlaceholderText("No disk image selected")
        self.image_line.setReadOnly(True)
        browse = QPushButton("Browse…")
        browse.setCursor(Qt.PointingHandCursor)
        browse.clicked.connect(self.choose_image)
        src.add_layout(_browse_row(self.image_line, browse))
        self.image_info = Pill("No image", None)
        src.add(self.image_info, 0, Qt.AlignLeft)
        col.addWidget(src)

        # Destination
        dst = Card("Recovery destination", "Recovered files must be saved to a different drive than the source.")
        self.output_line = QLineEdit(self.output_path)
        self.output_line.setReadOnly(True)
        outbtn = QPushButton("Browse…")
        outbtn.setCursor(Qt.PointingHandCursor)
        outbtn.clicked.connect(self.choose_output)
        dst.add_layout(_browse_row(self.output_line, outbtn))
        col.addWidget(dst)

        # Engines
        eng = Card("Recover files", "Run PhotoRec directly inside RecoverX, or open it in Terminal.")
        pills = QHBoxLayout()
        pills.setSpacing(8)
        self.photorec_pill = Pill("PhotoRec")
        self.testdisk_pill = Pill("TestDisk")
        pills.addWidget(self.photorec_pill)
        pills.addWidget(self.testdisk_pill)
        pills.addStretch()
        eng.add_layout(pills)
        self.engine_hint = label("", "small", wrap=True)
        eng.add(self.engine_hint)

        self.last_recovery_row = QWidget()
        self.last_recovery_row.setObjectName("transparent")
        lr = QHBoxLayout(self.last_recovery_row)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.setSpacing(8)
        self.last_recovery_pill = Pill("")
        lr.addWidget(self.last_recovery_pill)
        self.browse_last_btn = QPushButton("Browse files…")
        self.browse_last_btn.setObjectName("ghost")
        self.browse_last_btn.setCursor(Qt.PointingHandCursor)
        self.browse_last_btn.clicked.connect(self.open_last_recovery_browser)
        lr.addWidget(self.browse_last_btn)
        self.open_last_btn = QPushButton("Open folder")
        self.open_last_btn.setObjectName("ghost")
        self.open_last_btn.setCursor(Qt.PointingHandCursor)
        self.open_last_btn.clicked.connect(self.open_last_recovery_folder)
        lr.addWidget(self.open_last_btn)
        lr.addStretch()
        self.last_recovery_row.setVisible(False)
        eng.add(self.last_recovery_row)

        self.recover_btn = QPushButton("Recover files…  →")
        self.recover_btn.setObjectName("primary")
        self.recover_btn.setMinimumHeight(40)
        self.recover_btn.setCursor(Qt.PointingHandCursor)
        self.recover_btn.clicked.connect(self.open_recovery)
        eng.add(self.recover_btn)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.terminal_btn = QPushButton("Open in Terminal")
        self.terminal_btn.setMinimumHeight(36)
        self.terminal_btn.setCursor(Qt.PointingHandCursor)
        self.terminal_btn.clicked.connect(self.launch_photorec)
        self.testdisk_btn = QPushButton("TestDisk analysis")
        self.testdisk_btn.setMinimumHeight(36)
        self.testdisk_btn.setCursor(Qt.PointingHandCursor)
        self.testdisk_btn.clicked.connect(self.launch_testdisk)
        buttons.addWidget(self.terminal_btn)
        buttons.addWidget(self.testdisk_btn)
        eng.add_layout(buttons)

        self.browse_recovered_btn = QPushButton("Browse recovered files…")
        self.browse_recovered_btn.setMinimumHeight(36)
        self.browse_recovered_btn.setCursor(Qt.PointingHandCursor)
        self.browse_recovered_btn.clicked.connect(self.open_browser_dialog)
        eng.add(self.browse_recovered_btn)
        col.addWidget(eng)
        col.addStretch()

        scroll.setWidget(column)
        return scroll

    # ================================================================== State
    def update_workflow(self):
        has_disk = self.current_disk() is not None
        has_image = bool(self.image_path)
        recovered = bool(self.last_recovery and self.last_recovery.get("state") == "completed")
        states = [
            "done" if (has_disk or has_image) else "active",
            "done" if has_image else ("active" if has_disk else "pending"),
            "done" if recovered else ("active" if has_image else "pending"),
            "done" if self.browsed_recovery else ("active" if recovered else "pending"),
        ]
        for step, state in zip(self.steps, states):
            step.set_state(state)

    # ================================================================== Disks
    def refresh_disks(self):
        if self.worker and self.worker.isRunning():
            return
        self.status.set("●  Detecting drives…", "info")
        self.refresh_btn.setEnabled(False)
        self.disk_list.clear()
        self.disks = []
        self.drive_empty.set("Looking for drives…", "Querying diskutil for external disks.")
        self.drive_stack.setCurrentWidget(self.drive_empty)
        self.select_disk(-1)
        self.worker = DiskWorker()
        self.worker.found.connect(self.show_disks)
        self.worker.failed.connect(self.disk_error)
        self.worker.start()

    def show_disks(self, disks):
        self.refresh_btn.setEnabled(True)
        self.disks = disks
        self.disk_list.clear()
        for disk in disks:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 68))
            self.disk_list.addItem(item)
            self.disk_list.setItemWidget(item, DriveRow(disk, human_size(disk.size)))
        self.drive_count.setText(str(len(disks)))
        if disks:
            self.status.set(f"●  {len(disks)} external drive{'s' if len(disks) != 1 else ''}", "ok")
            self.drive_stack.setCurrentWidget(self.disk_list)
            self.disk_list.setCurrentRow(0)
        else:
            self.status.set("●  No external drives", "warn")
            self.drive_empty.set(
                "No external drives",
                "Connect your SD card reader or external disk,\nthen click Refresh.",
            )
            self.drive_stack.setCurrentWidget(self.drive_empty)
            self.select_disk(-1)

    def disk_error(self, message):
        self.refresh_btn.setEnabled(True)
        self.status.set("●  Detection failed", "error")
        self.drive_empty.set("Could not list drives", message)
        self.drive_stack.setCurrentWidget(self.drive_empty)

    def current_disk(self):
        row = self.disk_list.currentRow()
        return self.disks[row] if 0 <= row < len(self.disks) else None

    def select_disk(self, _row):
        d = self.current_disk()
        self.image_btn.setEnabled(d is not None)
        if d is None:
            for key in ("Device", "Raw device", "Capacity", "Write flag"):
                self.disk_grid.set_value(key, "—")
        else:
            self.disk_grid.set_value("Device", d.device)
            self.disk_grid.set_value("Raw device", d.raw)
            self.disk_grid.set_value("Capacity", f"{human_size(d.size)}  ({d.size:,} bytes)")
            ro_text = "Read-only (reported by macOS)" if is_macos() else "Read-only (reported by Windows)"
            self.disk_grid.set_value("Write flag", ro_text if d.readonly else "Writable — image before recovery")
        self.update_workflow()

    def open_about(self):
        AboutDialog(self).exec()

    def open_licenses(self):
        ThirdPartyDialog(self).exec()

    def open_imaging(self):
        disk = self.current_disk()
        if disk is None:
            return
        dialog = ImagingDialog(disk, self.image_folder, self)
        dialog.exec()
        self.image_folder = dialog.folder_line.text() or self.image_folder
        if dialog.image_path:
            self.set_image(dialog.image_path)
        self.refresh_disks()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.wait(5000)
        super().closeEvent(event)

    # ================================================================== Source / destination
    def set_image(self, path):
        self.image_path = path
        self.image_line.setText(path)
        self.image_line.setToolTip(path)
        try:
            size = human_size(os.path.getsize(path))
            self.image_info.set(f"●  Image ready  ·  {size}", "ok")
        except OSError:
            self.image_info.set("●  Image not readable", "error")
        self.check_engines()
        self.update_workflow()

    def choose_image(self):
        start = os.path.dirname(self.image_path) if self.image_path else self.image_folder
        path, _ = QFileDialog.getOpenFileName(
            self, "Select disk image", start,
            "Disk images (*.dd *.img *.dmg *.bin);;All files (*)",
        )
        if path:
            self.set_image(path)

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self, "Choose recovery destination", self.output_path)
        if path:
            self.output_path = path
            self.output_line.setText(path)
            self.output_line.setToolTip(path)

    # ================================================================== Engines
    def check_engines(self):
        p = find_tool("photorec")
        t = find_tool("testdisk")
        self.photorec_path = p
        self.testdisk_path = t
        self.photorec_pill.set("●  PhotoRec installed" if p else "○  PhotoRec missing", "ok" if p else "error")
        self.testdisk_pill.set("●  TestDisk installed" if t else "○  TestDisk missing", "ok" if t else "error")
        if not (p and t):
            hint = (
                "Install the engines with:  brew install testdisk"
                if is_macos()
                else "Download TestDisk/PhotoRec from cgsecurity.org or bundle alongside RecoverX."
            )
            self.engine_hint.setText(hint)
            set_role(self.engine_hint, "warn")
        elif not self.image_path:
            self.engine_hint.setText("Select or create a disk image to enable recovery.")
            set_role(self.engine_hint, None)
        else:
            self.engine_hint.setText("Filter by JPG / Sony ARW or video, watch live progress, and save to a job folder.")
            set_role(self.engine_hint, None)
        can_photorec = bool(p) and bool(self.image_path)
        self.recover_btn.setEnabled(can_photorec)
        self.terminal_btn.setEnabled(can_photorec)
        self.testdisk_btn.setEnabled(bool(t) and bool(self.image_path))

    def open_recovery(self):
        if not self.image_path or not Path(self.image_path).is_file():
            QMessageBox.warning(self, "Select an image", "Choose an existing disk image first.")
            return
        if not self.photorec_path:
            QMessageBox.warning(self, "PhotoRec not found", "Install it with: brew install testdisk")
            return
        dialog = RecoveryDialog(self.image_path, self.output_path, self)
        dialog.exec()
        if dialog.last_result:
            self.last_recovery = dialog.last_result
            st = self.last_recovery.get("state")
            n = self.last_recovery.get("total_files", 0)
            if st == "completed":
                self.last_recovery_pill.set(f"●  Last run: {n} file{'s' if n != 1 else ''} recovered", "ok")
            elif st == "cancelled":
                self.last_recovery_pill.set(f"●  Cancelled ({n} file{'s' if n != 1 else ''} saved)", "warn")
            else:
                self.last_recovery_pill.set("●  Last run failed", "error")
            job_dir = self.last_recovery.get("job_dir")
            has_dir = bool(job_dir and os.path.isdir(job_dir))
            self.browse_last_btn.setVisible(has_dir and n > 0)
            self.open_last_btn.setVisible(has_dir)
            self.last_recovery_row.setVisible(True)
            self.update_workflow()

    def open_last_recovery_folder(self):
        job_dir = (self.last_recovery or {}).get("job_dir")
        if job_dir and os.path.isdir(job_dir):
            open_path(job_dir)

    def open_last_recovery_browser(self):
        job_dir = (self.last_recovery or {}).get("job_dir")
        if job_dir and os.path.isdir(job_dir):
            BrowserDialog(job_dir, self).exec()
            self.browsed_recovery = True
            self.update_workflow()

    def open_browser_dialog(self):
        job_dir = (self.last_recovery or {}).get("job_dir")
        if job_dir and os.path.isdir(job_dir):
            folder = job_dir
        elif os.path.isdir(self.output_path) and any(
            not name.startswith(".") for name in os.listdir(self.output_path)
        ):
            folder = self.output_path
        else:
            start = self.output_path if os.path.isdir(self.output_path) else str(Path.home())
            folder = QFileDialog.getExistingDirectory(self, "Choose recovered files folder", start)
        if folder:
            BrowserDialog(folder, self).exec()
            self.browsed_recovery = True
            self.update_workflow()

    def launch_photorec(self):
        if not self.image_path or not Path(self.image_path).is_file():
            QMessageBox.warning(self, "Select an image", "Choose an existing disk image first.")
            return
        if not self.photorec_path:
            QMessageBox.warning(self, "PhotoRec not found", "Install it with: brew install testdisk")
            return
        Path(self.output_path).mkdir(parents=True, exist_ok=True)
        open_in_terminal(f"{shlex.quote(self.photorec_path)} {shlex.quote(self.image_path)}")
        QMessageBox.information(
            self, "PhotoRec launched",
            "PhotoRec has opened in Terminal with your disk image.\n\n"
            "In PhotoRec, select the appropriate partition or whole image, choose file types (JPG and Sony ARW if listed), "
            "then choose a recovery destination on a different drive. Do not choose the original SD card.",
        )

    def launch_testdisk(self):
        if not self.testdisk_path:
            QMessageBox.warning(self, "TestDisk not found", "Install it with: brew install testdisk")
            return
        if not self.image_path:
            QMessageBox.warning(self, "Image required", "Choose a disk image first. For safety, do not analyze the live SD card.")
            return
        open_in_terminal(f"{shlex.quote(self.testdisk_path)} {shlex.quote(self.image_path)}")
        QMessageBox.information(
            self, "TestDisk launched",
            "TestDisk opened against the disk image. Do not select Write; use Analyse / Quick Search only.",
        )
