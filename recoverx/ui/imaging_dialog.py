"""Disk imaging dialog: verify the source, choose a destination, image with progress and cancel."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QVBoxLayout,
)

from ..disks import Disk, get_disk, mount_disk, unmount_disk
from ..imaging import (
    DestinationError, ImagingJob, check_destination, clear_volume_cache, default_image_name,
)
from ..platform import is_macos, open_permission_settings
from ..utils import human_duration, human_size
from .styles import DARK_STYLE
from .widgets import Card, KeyValueGrid, Pill, label, set_role


class _PasswordDialog(QDialog):
    """Dark-themed macOS administrator password prompt for sudo."""

    def __init__(self, raw_device: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Administrator password")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.setFixedWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        card = Card(
            "Administrator password",
            f"Enter your macOS password to read {raw_device} (read-only) and create the disk image.",
            margins=(18, 16, 18, 16),
            spacing=10,
        )
        self.input = QLineEdit()
        self.input.setEchoMode(QLineEdit.Password)
        self.input.setPlaceholderText("macOS password")
        self.input.textChanged.connect(self._on_text)
        card.add(self.input)
        root.addWidget(card)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.auth_btn = QPushButton("Authenticate")
        self.auth_btn.setObjectName("primary")
        self.auth_btn.setDefault(True)
        self.auth_btn.setEnabled(False)
        self.auth_btn.clicked.connect(self.accept)
        for b in (cancel_btn, self.auth_btn):
            b.setMinimumHeight(36)
            b.setCursor(Qt.PointingHandCursor)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(self.auth_btn)
        root.addLayout(buttons)

        self.input.setFocus()

    def _on_text(self, text: str):
        self.auth_btn.setEnabled(bool(text))

    def password(self) -> Optional[str]:
        return self.input.text() if self.exec() == QDialog.Accepted and self.input.text() else None


class ImagingDialog(QDialog):
    def __init__(self, disk: Disk, default_folder: str, parent=None):
        super().__init__(parent)
        self.disk = disk
        self.job = None
        self.result_image = None
        self.close_when_done = False
        self.setWindowTitle(f"Create disk image — {disk.id}")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.setMinimumWidth(660)
        self._build(default_folder)
        self._validate()
        self.adjustSize()

    # ================================================================== UI
    def _build(self, default_folder):
        d = self.disk
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 22)
        root.setSpacing(14)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(label("Create disk image", "heading"))
        titles.addWidget(label("Copies every sector of the disk into an image file on another drive.", "muted", wrap=True))
        head.addLayout(titles, 1)
        head.addWidget(Pill("●  Read-only source", "ok"), 0, Qt.AlignTop)
        root.addLayout(head)
        root.addSpacing(4)

        # 1 — Source
        self.src_card = Card("Source disk", number=1)
        self.src_card.badge.set_state("done")
        self.src_card.add(KeyValueGrid([
            ("Name", d.name),
            ("Identifier", d.id, True),
            ("Capacity", f"{human_size(d.size)}  ({d.size:,} bytes)"),
            ("Raw device", d.raw, True),
            ("Protocol", d.protocol),
            ("Block size", f"{d.block_size} bytes"),
        ], columns=2))
        root.addWidget(self.src_card)

        # 2 — Destination
        self.dst_card = Card("Image destination", "Must be a different drive with enough free space.", number=2)
        self.dst_card.add(label("Folder", "key"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.folder_line = QLineEdit(default_folder)
        self.folder_line.setReadOnly(True)
        self.folder_line.setToolTip(default_folder)
        row.addWidget(self.folder_line, 1)
        self.folder_btn = QPushButton("Browse…")
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        self.folder_btn.clicked.connect(self._choose_folder)
        row.addWidget(self.folder_btn)
        self.dst_card.add_layout(row)
        self.dst_card.add(label("File name", "key"))
        self.name_line = QLineEdit(default_image_name(d))
        self.name_line.textChanged.connect(self._validate)
        self.dst_card.add(self.name_line)
        self.dest_status = label("", wrap=True)
        self.dst_card.add(self.dest_status)
        root.addWidget(self.dst_card)

        # 3 — Confirm
        self.conf_card = Card("Confirm the source", number=3)
        prompt = label(
            f"Type <b style='color:#FFFFFF'>{d.id}</b> to confirm this is the disk you want to image.", "dim",
        )
        prompt.setTextFormat(Qt.RichText)
        self.conf_card.add(prompt)
        self.confirm_line = QLineEdit()
        self.confirm_line.setPlaceholderText(d.id)
        self.confirm_line.textChanged.connect(self._validate)
        self.conf_card.add(self.confirm_line)
        self.unmount_box = QCheckBox("Unmount the disk's volumes first  (recommended · does not write to the disk)")
        self.unmount_box.setChecked(is_macos())
        self.conf_card.add(self.unmount_box)
        self.remount_box = QCheckBox("Remount when finished  (macOS may then write metadata to the disk)")
        self.conf_card.add(self.remount_box)
        if not is_macos():
            self.unmount_box.setVisible(False)
            self.remount_box.setVisible(False)
        root.addWidget(self.conf_card)

        # Progress (hidden until started)
        self.prog_card = Card(margins=(20, 18, 20, 18), spacing=10)
        top = QHBoxLayout()
        self.percent = label("0%", "bigNumber")
        top.addWidget(self.percent)
        top.addStretch()
        self.state_pill = Pill("Waiting", "info")
        top.addWidget(self.state_pill, 0, Qt.AlignVCenter)
        self.prog_card.add_layout(top)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.prog_card.add(self.progress)
        self.stats = label("", "muted", wrap=True, selectable=True)
        self.prog_card.add(self.stats)
        self.target_label = label("", "small", wrap=True, selectable=True)
        self.prog_card.add(self.target_label)
        self.prog_card.setVisible(False)
        root.addWidget(self.prog_card)

        root.addStretch()

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch()
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        buttons.addWidget(self.close_btn)
        self.cancel_btn = QPushButton("Cancel imaging")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.setVisible(False)
        buttons.addWidget(self.cancel_btn)
        self.copy_sha_btn = QPushButton("Copy SHA-256")
        self.copy_sha_btn.clicked.connect(self._copy_sha256)
        self.copy_sha_btn.setVisible(False)
        buttons.addWidget(self.copy_sha_btn)
        self.use_btn = QPushButton("Use as recovery source  →")
        self.use_btn.setObjectName("primary")
        self.use_btn.clicked.connect(self.accept)
        self.use_btn.setVisible(False)
        buttons.addWidget(self.use_btn)
        self.start_btn = QPushButton("Start imaging")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._start)
        buttons.addWidget(self.start_btn)
        for b in (self.close_btn, self.cancel_btn, self.copy_sha_btn, self.use_btn, self.start_btn):
            b.setMinimumHeight(38)
            b.setCursor(Qt.PointingHandCursor)
        root.addLayout(buttons)

    def _show_setup(self, visible):
        """Setup cards while configuring; progress card while imaging / after completion."""
        self.dst_card.setVisible(visible)
        self.conf_card.setVisible(visible)
        self.prog_card.setVisible(not visible)
        self.layout().activate()
        self.resize(self.width(), self.sizeHint().height())

    def _choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose image destination", self.folder_line.text())
        if path:
            self.folder_line.setText(path)
            self.folder_line.setToolTip(path)
            self._validate()

    def _target_path(self):
        return os.path.join(self.folder_line.text(), self.name_line.text().strip())

    def _validate(self):
        ok_dest = False
        try:
            summary = check_destination(self.disk, self.folder_line.text(), self.name_line.text().strip())
            self.dest_status.setText("●  " + summary)
            set_role(self.dest_status, "ok")
            ok_dest = True
        except DestinationError as exc:
            self.dest_status.setText("●  " + str(exc))
            set_role(self.dest_status, "error")
        confirmed = self.confirm_line.text().strip() == self.disk.id
        set_role(self.confirm_line, "ok" if confirmed else None)
        self.dst_card.badge.set_state("done" if ok_dest else "active")
        self.conf_card.badge.set_state("done" if confirmed else ("active" if ok_dest else "pending"))
        self.start_btn.setEnabled(ok_dest and confirmed and self.job is None)

    # ================================================================== Imaging
    def _start(self):
        current = get_disk(self.disk.id)
        if current is None or current.size != self.disk.size or current.name != self.disk.name:
            QMessageBox.critical(
                self, "Disk changed",
                f"{self.disk.id} is no longer the disk you selected (it may have been removed or renumbered).\n\n"
                "Close this window, refresh the drive list and select the disk again.",
            )
            return
        clear_volume_cache()
        try:
            check_destination(self.disk, self.folder_line.text(), self.name_line.text().strip())
        except DestinationError as exc:
            QMessageBox.warning(self, "Destination problem", str(exc))
            self._validate()
            return

        pw = ""
        if is_macos():
            pw = _PasswordDialog(self.disk.raw, self).password() or ""
            if not pw:
                return

        if is_macos() and self.unmount_box.isChecked():
            try:
                unmount_disk(self.disk.id)
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(
                    self, "Could not unmount",
                    f"{exc}\n\nClose any Finder windows or apps using the disk and try again, "
                    "or untick the unmount option.",
                )
                return

        target = self._target_path()
        self.start_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self.copy_sha_btn.setVisible(False)
        self.use_btn.setVisible(False)
        self.result_sha256 = None
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)
        self.progress.setValue(0)
        set_role(self.progress, None)
        self.percent.setText("0%")
        self.stats.setText("Authenticating…")
        set_role(self.stats, None)
        self.state_pill.set("Authorizing", "info")
        self.target_label.setText(f"{self.disk.raw}  →  {target}")
        self._show_setup(False)

        self.job = ImagingJob(self.disk, target, self)
        self.job.progress.connect(self._on_progress)
        self.job.finished.connect(self._on_finished)
        self.job.start(pw)

    def _on_progress(self, st):
        state = st.get("state")
        if state == "authorizing":
            return
        if state == "starting":
            self.state_pill.set("Opening disk", "info")
            self.stats.setText("Opening source disk…")
            return
        done = st.get("bytes_done", 0)
        total = st.get("total") or self.disk.size
        frac = done / total if total else 0
        self.progress.setValue(int(frac * 1000))
        self.percent.setText(f"{frac * 100:.1f}%")
        bad = st.get("bad_sectors", 0)
        self.stats.setText(
            f"{human_size(done)} of {human_size(total)}   ·   {human_size(st.get('rate') or 0)}/s   ·   "
            f"{human_duration(st.get('eta'))} remaining"
        )
        if self.job and self.job.cancel_requested:
            self.state_pill.set("Cancelling…", "warn")
        elif bad:
            self.state_pill.set(f"Imaging · {bad} unreadable sector{'s' if bad != 1 else ''}", "warn")
        else:
            self.state_pill.set("Imaging", "info")

    def _on_finished(self, st):
        state = st.get("state")
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(True)
        self.job = None

        if is_macos() and self.remount_box.isChecked():
            try:
                mount_disk(self.disk.id)
            except Exception:  # noqa: BLE001
                pass

        unmounted_kept = is_macos() and self.unmount_box.isChecked() and not self.remount_box.isChecked()

        if state == "completed":
            self.result_image = st.get("image")
            self.result_sha256 = st.get("sha256")
            bad = st.get("bad_sectors", 0)
            self.progress.setValue(1000)
            set_role(self.progress, "ok")
            self.percent.setText("100%")
            self.state_pill.set(
                "●  Completed" + (f" · {bad} unreadable" if bad else ""), "warn" if bad else "ok"
            )
            extra = "\nSource disk left unmounted to protect it from writes — safe to eject." if unmounted_kept else ""
            self.stats.setText(
                f"SHA-256  {self.result_sha256}"
                + (f"\n{bad} unreadable sector(s) were zero-filled — see the .log.json file." if bad else "")
                + extra
            )
            set_role(self.stats, None)
            self.target_label.setText(self.result_image or "")
            self.copy_sha_btn.setText("Copy SHA-256")
            self.copy_sha_btn.setVisible(bool(self.result_sha256))
            self.use_btn.setVisible(True)
            self.use_btn.setDefault(True)
        else:
            if state == "cancelled":
                title, text = "Imaging cancelled", "The partial image was deleted."
            elif state == "auth_cancelled":
                title, text = "Authorization cancelled", "Nothing was read from the disk."
            elif state == "auth_failed":
                title = "Authentication failed"
                text = st.get("error") or "Incorrect administrator password. Please try again."
            else:
                title = "Imaging failed"
                text = st.get("error") or "Unknown error."
                if st.get("image"):
                    text += f"\n\nPartial image kept at:\n{st.get('image')}"
            if unmounted_kept and state in ("cancelled", "failed"):
                text += "\n\nThe source disk remains unmounted to avoid macOS writes."
            self._show_setup(True)
            self.start_btn.setVisible(True)
            self.name_line.setText(default_image_name(self.disk))
            self._validate()
            if st.get("error_code") == "full_disk_access":
                self._show_full_disk_access_help()
            elif state == "auth_failed":
                QMessageBox.warning(self, title, text)
            elif state == "failed":
                QMessageBox.critical(self, title, text)
            else:
                self.dest_status.setText(f"●  {title}. {text}")
                set_role(self.dest_status, "warn")

        if self.close_when_done:
            self.reject()

    def _copy_sha256(self):
        if not getattr(self, "result_sha256", None):
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.result_sha256)
            self.copy_sha_btn.setText("Copied")
            QTimer.singleShot(1600, lambda: self.copy_sha_btn.setText("Copy SHA-256"))

    def _show_full_disk_access_help(self):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Full Disk Access required")
        box.setText(f"macOS blocked reading {self.disk.raw}.")
        host_app = "RecoverX.app" if getattr(sys, "frozen", False) else "your Terminal / IDE app"
        box.setInformativeText(
            f"On macOS, reading raw disk devices (/dev/rdiskN) requires Full Disk Access for {host_app}.\n\n"
            "1. Click 'Open Full Disk Access Settings' below.\n"
            f"2. Enable Full Disk Access for {host_app}.\n"
            f"3. Quit and reopen {host_app}, then try again."
        )
        open_btn = box.addButton("Open Full Disk Access Settings", QMessageBox.AcceptRole)
        box.addButton("Close", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == open_btn:
            open_permission_settings()

    def _cancel(self):
        if not self.job:
            return
        if QMessageBox.question(self, "Cancel imaging?", "Stop imaging and delete the partial image?") \
                != QMessageBox.Yes:
            return
        self.cancel_btn.setEnabled(False)
        self.state_pill.set("Cancelling…", "warn")
        self.job.cancel()

    def reject(self):
        if self.job and self.job.running:
            if QMessageBox.question(self, "Imaging in progress", "Cancel imaging and close this window?") \
                    != QMessageBox.Yes:
                return
            self.close_when_done = True
            self.cancel_btn.setEnabled(False)
            self.job.cancel()
            return
        super().reject()

    def closeEvent(self, event):
        if self.job and self.job.running:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)

    @property
    def image_path(self):
        return self.result_image if self.result_image and Path(self.result_image).is_file() else None
