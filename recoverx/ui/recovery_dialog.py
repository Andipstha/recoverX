"""PhotoRec recovery dialog: file-type filtering, partition scope, live progress, cancel & resume."""

from __future__ import annotations

import os
import subprocess
from typing import Dict, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..recovery import (
    FORMAT_OPTIONS, PRESETS, PhotoRecJob, RecoveryConfig, RecoveryError, ResumableSession,
    check_recovery_destination, find_resumable_sessions, inspect_image_partitions,
)
from ..utils import human_duration, human_size
from .browser_dialog import BrowserDialog
from .styles import DARK_STYLE
from .widgets import Card, KeyValueGrid, Pill, label, overline, set_role


class _PartitionWorker(QThread):
    found = Signal(list)

    def __init__(self, image_path: str):
        super().__init__()
        self.image_path = image_path

    def run(self):
        self.found.emit(inspect_image_partitions(self.image_path))


class RecoveryDialog(QDialog):
    def __init__(self, image_path: str, output_root: str, parent=None):
        super().__init__(parent)
        self.image_path = image_path
        self.output_root = output_root
        self.job: Optional[PhotoRecJob] = None
        self.last_result: Optional[dict] = None
        self.close_when_done = False
        self._active_preset: Optional[str] = "photos"
        self._syncing_boxes = False
        self._resumable: Optional[ResumableSession] = None
        self._last_job_dir: Optional[str] = None
        self._part_worker: Optional[_PartitionWorker] = None
        self._dest_ok = False

        self.setWindowTitle(f"Recover files — {os.path.basename(image_path)}")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.resize(720, 740)
        self.setMinimumSize(640, 560)

        self._build()
        self._check_destination()
        self._apply_preset("photos")
        self._refresh_resumable()
        self._probe_partitions()

    # ================================================================== UI
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 22)
        root.setSpacing(14)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(label("Recover files", "heading"))
        titles.addWidget(label(
            "Scans the disk image with PhotoRec and writes recovered files to a new job folder.",
            "muted", wrap=True,
        ))
        head.addLayout(titles, 1)
        head.addWidget(Pill("●  Read-only image", "ok"), 0, Qt.AlignTop)
        root.addLayout(head)

        # ---------- Setup scroll area ----------
        self.setup_scroll = QScrollArea()
        self.setup_scroll.setWidgetResizable(True)
        self.setup_scroll.setFrameShape(QFrame.NoFrame)
        self.setup_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        setup_widget = QWidget()
        setup_widget.setObjectName("transparent")
        sl = QVBoxLayout(setup_widget)
        sl.setContentsMargins(0, 2, 6, 4)
        sl.setSpacing(14)

        # Resume banner
        self.resume_card = Card(margins=(18, 14, 18, 14), spacing=8)
        rrow = QHBoxLayout()
        rrow.setSpacing(12)
        rtexts = QVBoxLayout()
        rtexts.setSpacing(2)
        self.resume_title = label("Interrupted scan found", "cardTitle")
        self.resume_detail = label("", "small", wrap=True)
        rtexts.addWidget(self.resume_title)
        rtexts.addWidget(self.resume_detail)
        rrow.addLayout(rtexts, 1)
        self.resume_banner_btn = QPushButton("Resume scan  →")
        self.resume_banner_btn.setObjectName("primary")
        self.resume_banner_btn.setCursor(Qt.PointingHandCursor)
        self.resume_banner_btn.clicked.connect(self._resume_from_banner)
        rrow.addWidget(self.resume_banner_btn)
        self.resume_card.add_layout(rrow)
        self.resume_card.setVisible(False)
        sl.addWidget(self.resume_card)

        # Card 1: Source & scope
        self.src_card = Card("Source & scope", number=1)
        self.src_card.badge.set_state("done")
        try:
            img_size = human_size(os.path.getsize(self.image_path))
        except OSError:
            img_size = "—"
        self.src_grid = KeyValueGrid([
            ("Image", os.path.basename(self.image_path)),
            ("Size", img_size),
            ("Destination", self.output_root, True),
            ("Status", "Checking…"),
        ], columns=2)
        self.src_card.add(self.src_grid)
        self.src_card.add(label("Scan scope", "key"))
        self.scope_combo = QComboBox()
        self.scope_combo.addItem(f"Whole image — recommended ({img_size})", None)
        self.src_card.add(self.scope_combo)
        sl.addWidget(self.src_card)

        # Card 2: File types
        self.fmt_card = Card("File types", "Choose a preset or customize individual PhotoRec signatures.", number=2)
        self.fmt_card.badge.set_state("done")
        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        self.preset_buttons: Dict[str, QPushButton] = {}
        for key, (title, _keys, _desc) in PRESETS.items():
            btn = QPushButton(title)
            btn.setObjectName("chip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._apply_preset(k))
            self.preset_buttons[key] = btn
            chips_row.addWidget(btn)
        chips_row.addStretch()
        self.fmt_card.add_layout(chips_row)

        self.fmt_summary = label("", "small", wrap=True)
        self.fmt_card.add(self.fmt_summary)

        self.custom_toggle = QPushButton("Customize file formats ▸")
        self.custom_toggle.setObjectName("ghost")
        self.custom_toggle.setCursor(Qt.PointingHandCursor)
        self.custom_toggle.clicked.connect(self._toggle_custom_formats)
        self.fmt_card.add(self.custom_toggle, 0, Qt.AlignLeft)

        self.custom_panel = QFrame()
        self.custom_panel.setObjectName("subcard")
        cp = QVBoxLayout(self.custom_panel)
        cp.setContentsMargins(14, 12, 14, 12)
        cp.setSpacing(10)
        self.format_boxes: Dict[str, QCheckBox] = {}
        categories = []
        for opt in FORMAT_OPTIONS:
            if opt.category not in categories:
                categories.append(opt.category)
        for cat in categories:
            cp.addWidget(overline(cat))
            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(6)
            opts = [o for o in FORMAT_OPTIONS if o.category == cat]
            for i, opt in enumerate(opts):
                box = QCheckBox(opt.label)
                box.toggled.connect(self._on_box_toggled)
                self.format_boxes[opt.key] = box
                r, c = divmod(i, 2)
                grid.addWidget(box, r, c)
            cp.addLayout(grid)
        self.custom_panel.setVisible(False)
        self.fmt_card.add(self.custom_panel)
        sl.addWidget(self.fmt_card)

        # Card 3: Advanced options (collapsible)
        self.adv_card = Card(margins=(20, 14, 20, 14), spacing=8)
        self.adv_toggle = QPushButton("Advanced options ▸")
        self.adv_toggle.setObjectName("ghost")
        self.adv_toggle.setCursor(Qt.PointingHandCursor)
        self.adv_toggle.clicked.connect(self._toggle_advanced)
        self.adv_card.add(self.adv_toggle, 0, Qt.AlignLeft)

        self.adv_panel = QWidget()
        self.adv_panel.setObjectName("transparent")
        ap = QVBoxLayout(self.adv_panel)
        ap.setContentsMargins(6, 2, 0, 2)
        ap.setSpacing(8)
        self.paranoid_box = QCheckBox("Paranoid mode  (verify recovered file headers · recommended)")
        self.paranoid_box.setChecked(True)
        self.corrupted_box = QCheckBox("Keep corrupted or truncated files")
        self.corrupted_box.setChecked(False)
        ap.addWidget(self.paranoid_box)
        ap.addWidget(self.corrupted_box)
        self.adv_panel.setVisible(False)
        self.adv_card.add(self.adv_panel)
        sl.addWidget(self.adv_card)

        sl.addStretch()
        self.setup_scroll.setWidget(setup_widget)
        root.addWidget(self.setup_scroll, 1)

        # ---------- Progress card (hidden until scan starts) ----------
        self.prog_card = Card(margins=(22, 20, 22, 20), spacing=12)
        ptop = QHBoxLayout()
        self.percent = label("0.0%", "bigNumber")
        ptop.addWidget(self.percent)
        ptop.addStretch()
        self.state_pill = Pill("Scanning", "info")
        ptop.addWidget(self.state_pill, 0, Qt.AlignVCenter)
        self.prog_card.add_layout(ptop)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.prog_card.add(self.progress)

        self.stats = label("", "muted", wrap=True, selectable=True)
        self.prog_card.add(self.stats)

        rec_box = QFrame()
        rec_box.setObjectName("subcard")
        rbl = QVBoxLayout(rec_box)
        rbl.setContentsMargins(14, 12, 14, 12)
        rbl.setSpacing(8)
        rhead = QHBoxLayout()
        rhead.addWidget(overline("Recovered files"))
        rhead.addStretch()
        self.files_pill = Pill("0 files", None)
        rhead.addWidget(self.files_pill)
        rbl.addLayout(rhead)
        self.ext_breakdown = label("Waiting for PhotoRec…", "mono", wrap=True, selectable=True)
        rbl.addWidget(self.ext_breakdown)
        self.prog_card.add(rec_box)

        self.job_dir_label = label("", "small", wrap=True, selectable=True)
        self.prog_card.add(self.job_dir_label)
        self.prog_card.setVisible(False)
        root.addWidget(self.prog_card)
        self.prog_spacer = QWidget()
        self.prog_spacer.setObjectName("transparent")
        self.prog_spacer.setVisible(False)
        root.addWidget(self.prog_spacer, 1)

        # ---------- Footer ----------
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.open_folder_btn = QPushButton("Open output folder")
        self.open_folder_btn.clicked.connect(self._open_output_folder)
        self.open_folder_btn.setVisible(False)
        buttons.addWidget(self.open_folder_btn)
        buttons.addStretch()

        self.new_scan_btn = QPushButton("New scan")
        self.new_scan_btn.clicked.connect(self._back_to_setup)
        self.new_scan_btn.setVisible(False)
        buttons.addWidget(self.new_scan_btn)

        self.resume_done_btn = QPushButton("Resume scan")
        self.resume_done_btn.setObjectName("primary")
        self.resume_done_btn.clicked.connect(self._resume_from_finished)
        self.resume_done_btn.setVisible(False)
        buttons.addWidget(self.resume_done_btn)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        buttons.addWidget(self.close_btn)

        self.cancel_btn = QPushButton("Cancel scan")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.setVisible(False)
        buttons.addWidget(self.cancel_btn)

        self.start_btn = QPushButton("Start recovery  →")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._start)
        buttons.addWidget(self.start_btn)

        self.browse_btn = QPushButton("Browse recovered files…  →")
        self.browse_btn.setObjectName("primary")
        self.browse_btn.clicked.connect(self._open_browser)
        self.browse_btn.setVisible(False)
        buttons.addWidget(self.browse_btn)

        for b in (
            self.open_folder_btn, self.new_scan_btn, self.resume_done_btn,
            self.close_btn, self.cancel_btn, self.start_btn, self.browse_btn,
        ):
            b.setMinimumHeight(38)
            b.setCursor(Qt.PointingHandCursor)
        root.addLayout(buttons)

    # ================================================================== Setup helpers
    def _check_destination(self):
        try:
            summary = check_recovery_destination(self.image_path, self.output_root)
            self.src_grid.set_value("Status", f"Ready  ·  {summary}")
            set_role(self.src_grid.values["Status"], "ok")
            self._dest_ok = True
        except RecoveryError as exc:
            self.src_grid.set_value("Status", str(exc))
            set_role(self.src_grid.values["Status"], "error")
            self._dest_ok = False
        self._update_start_enabled()

    def _refresh_resumable(self):
        sessions = find_resumable_sessions(self.output_root, self.image_path)
        self._resumable = sessions[0] if sessions else None
        if self._resumable:
            s = self._resumable
            if s.total_sectors > 0:
                done = max(0, s.total_sectors - s.remaining_sectors)
                pct = f"{min(99.9, done * 100 / s.total_sectors):.1f}% done"
            else:
                pct = f"{s.remaining_sectors:,} sectors left"
            self.resume_detail.setText(
                f"Stopped {s.timestamp}  ·  {pct}  ·  {s.recovered_files} file(s) already saved in {os.path.basename(s.job_dir)}"
            )
            self.resume_card.setVisible(True)
        else:
            self.resume_card.setVisible(False)

    def _probe_partitions(self):
        self._part_worker = _PartitionWorker(self.image_path)
        self._part_worker.found.connect(self._on_partitions_found)
        self._part_worker.start()

    def _on_partitions_found(self, partitions):
        current = self.scope_combo.currentData()
        self.scope_combo.clear()
        for p in partitions:
            self.scope_combo.addItem(p.label, p.number)
        idx = self.scope_combo.findData(current)
        if idx >= 0:
            self.scope_combo.setCurrentIndex(idx)

    def _toggle_custom_formats(self):
        vis = not self.custom_panel.isVisible()
        self.custom_panel.setVisible(vis)
        self.custom_toggle.setText("Customize file formats ▾" if vis else "Customize file formats ▸")

    def _toggle_advanced(self):
        vis = not self.adv_panel.isVisible()
        self.adv_panel.setVisible(vis)
        self.adv_toggle.setText("Advanced options ▾" if vis else "Advanced options ▸")

    def _apply_preset(self, key: str):
        self._active_preset = key
        _title, keys, desc = PRESETS[key]
        self._syncing_boxes = True
        try:
            for k, box in self.format_boxes.items():
                box.setChecked(True if keys is None else (k in keys))
        finally:
            self._syncing_boxes = False
        for k, btn in self.preset_buttons.items():
            btn.setChecked(k == key)
        self.fmt_summary.setText(desc)
        set_role(self.fmt_summary, None)
        self.fmt_card.badge.set_state("done")
        self._update_start_enabled()

    def _on_box_toggled(self):
        if self._syncing_boxes:
            return
        selected = frozenset(k for k, box in self.format_boxes.items() if box.isChecked())
        matched = None
        if len(selected) == len(self.format_boxes):
            matched = "all"
        else:
            for key, (_title, pkeys, _desc) in PRESETS.items():
                if pkeys is not None and selected == pkeys:
                    matched = key
                    break
        self._active_preset = matched
        for k, btn in self.preset_buttons.items():
            btn.setChecked(k == matched)

        if not selected:
            self.fmt_summary.setText("Select at least one file type to scan.")
            set_role(self.fmt_summary, "error")
            self.fmt_card.badge.set_state("active")
        elif matched:
            self.fmt_summary.setText(PRESETS[matched][2])
            set_role(self.fmt_summary, None)
            self.fmt_card.badge.set_state("done")
        else:
            names = ", ".join(k.upper() for k in sorted(selected))
            self.fmt_summary.setText(f"Custom ({len(selected)} selected): {names}")
            set_role(self.fmt_summary, None)
            self.fmt_card.badge.set_state("done")
        self._update_start_enabled()

    def _selected_formats(self):
        if self._active_preset == "all":
            return None
        return frozenset(k for k, box in self.format_boxes.items() if box.isChecked())

    def _update_start_enabled(self):
        fmts = self._selected_formats()
        valid_fmts = fmts is None or len(fmts) > 0
        self.start_btn.setEnabled(bool(self._dest_ok and valid_fmts and self.job is None))

    # ================================================================== Execution
    def _show_setup(self, visible: bool):
        self.setup_scroll.setVisible(visible)
        self.prog_card.setVisible(not visible)
        self.prog_spacer.setVisible(not visible)

    def _start(self):
        config = RecoveryConfig(
            image_path=self.image_path,
            output_root=self.output_root,
            formats=self._selected_formats(),
            partition=self.scope_combo.currentData(),
            paranoid=self.paranoid_box.isChecked(),
            keep_corrupted=self.corrupted_box.isChecked(),
        )
        self._launch_job(config)

    def _resume_from_banner(self):
        if not self._resumable:
            return
        self._launch_job(RecoveryConfig(
            image_path=self.image_path,
            output_root=self.output_root,
            resume_job_dir=self._resumable.job_dir,
        ))

    def _resume_from_finished(self):
        if not self._last_job_dir:
            return
        self._launch_job(RecoveryConfig(
            image_path=self.image_path,
            output_root=self.output_root,
            resume_job_dir=self._last_job_dir,
        ))

    def _launch_job(self, config: RecoveryConfig):
        self._show_setup(False)
        self.start_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)
        self.new_scan_btn.setVisible(False)
        self.resume_done_btn.setVisible(False)
        self.browse_btn.setVisible(False)
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)

        self.progress.setRange(0, 0)
        set_role(self.progress, None)
        self.percent.setText("0.0%")
        self.state_pill.set("Starting PhotoRec", "info")
        self.stats.setText("Initializing scan…")
        self.files_pill.set("0 files", None)
        self.ext_breakdown.setText("Scanning sectors…")
        self.job_dir_label.setText("")

        self.job = PhotoRecJob(config, self)
        self.job.progress.connect(self._on_progress)
        self.job.finished.connect(self._on_finished)
        try:
            self.job.start()
        except Exception as exc:  # noqa: BLE001
            self.job = None
            self._show_setup(True)
            self.cancel_btn.setVisible(False)
            self.start_btn.setVisible(True)
            self.close_btn.setVisible(True)
            QMessageBox.critical(self, "Could not start PhotoRec", str(exc))

    def _format_breakdown(self, by_ext: dict) -> str:
        if not by_ext:
            return "No files carved yet."
        parts = [f"{ext.upper()} · {cnt}" for ext, cnt in sorted(by_ext.items(), key=lambda kv: (-kv[1], kv[0]))]
        return "   ".join(parts)

    def _on_progress(self, st: dict):
        self._last_job_dir = st.get("job_dir") or self._last_job_dir
        if self._last_job_dir:
            self.job_dir_label.setText(f"Output: {self._last_job_dir}")

        sector_done = st.get("sector_done", 0)
        sector_total = st.get("sector_total", 0)
        frac = st.get("fraction", 0.0)
        if sector_total > 0 and sector_done > 0:
            if self.progress.maximum() == 0:
                self.progress.setRange(0, 1000)
            self.progress.setValue(int(frac * 1000))
            self.percent.setText(f"{frac * 100:.1f}%")
            sector_str = f"Sector {sector_done:,} / {sector_total:,}"
        else:
            if self.progress.maximum() != 0:
                self.progress.setRange(0, 0)
            self.percent.setText("…")
            sector_str = f"{sector_total:,} sectors total" if sector_total else "Inspecting image"

        pass_num = st.get("pass_num", 0)
        if st.get("state") == "cancelling":
            self.state_pill.set("Cancelling…", "warn")
        elif pass_num:
            self.state_pill.set(f"Scanning · Pass {pass_num}", "info")
        else:
            self.state_pill.set("Scanning", "info")

        elapsed = human_duration(st.get("elapsed"))
        eta = human_duration(st.get("eta"))
        self.stats.setText(f"{sector_str}   ·   Elapsed {elapsed}   ·   {eta} remaining")

        total_files = st.get("total_files", 0)
        self.files_pill.set(f"{total_files} file{'s' if total_files != 1 else ''}", "ok" if total_files else None)
        self.ext_breakdown.setText(self._format_breakdown(st.get("by_ext") or {}))

    def _on_finished(self, st: dict):
        self.job = None
        self.last_result = st
        self._last_job_dir = st.get("job_dir") or self._last_job_dir
        if self._last_job_dir:
            self.job_dir_label.setText(f"Output: {self._last_job_dir}")

        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(True)
        self.new_scan_btn.setVisible(True)
        has_dir = bool(self._last_job_dir and os.path.isdir(self._last_job_dir))
        self.open_folder_btn.setVisible(has_dir)

        state = st.get("state")
        total_files = st.get("total_files", 0)
        self.browse_btn.setVisible(has_dir and total_files > 0)
        by_ext = st.get("by_ext") or {}
        elapsed = human_duration(st.get("elapsed"))
        self.files_pill.set(f"{total_files} file{'s' if total_files != 1 else ''}", "ok" if total_files else None)
        self.ext_breakdown.setText(self._format_breakdown(by_ext) if total_files else "No matching files were found.")

        self.progress.setRange(0, 1000)
        if state == "completed":
            self.progress.setValue(1000)
            set_role(self.progress, "ok")
            self.percent.setText("100%")
            self.state_pill.set("●  Completed", "ok")
            self.stats.setText(f"Finished in {elapsed}   ·   {total_files} file(s) recovered")
        elif state == "cancelled":
            resumable = bool(st.get("resumable"))
            frac = (st["sector_done"] / st["sector_total"]) if st.get("sector_total") else 0.0
            self.progress.setValue(int(frac * 1000))
            self.percent.setText(f"{frac * 100:.1f}%")
            self.state_pill.set("Cancelled · resumable" if resumable else "Cancelled", "warn")
            self.stats.setText(
                f"Stopped after {elapsed}. Saved {total_files} file(s) so far."
                + (" You can resume from where it stopped." if resumable else "")
            )
            self.resume_done_btn.setVisible(resumable)
        else:
            self.progress.setValue(0)
            self.percent.setText("Failed")
            self.state_pill.set("●  Failed", "error")
            self.stats.setText(st.get("error") or "PhotoRec exited with an error.")

        if self.close_when_done:
            self.accept()

    def _back_to_setup(self):
        self._show_setup(True)
        self.open_folder_btn.setVisible(False)
        self.new_scan_btn.setVisible(False)
        self.resume_done_btn.setVisible(False)
        self.browse_btn.setVisible(False)
        self.start_btn.setVisible(True)
        self._refresh_resumable()
        self._check_destination()

    def _open_output_folder(self):
        if self._last_job_dir and os.path.isdir(self._last_job_dir):
            subprocess.Popen(["open", self._last_job_dir])

    def _open_browser(self):
        if self._last_job_dir and os.path.isdir(self._last_job_dir):
            BrowserDialog(self._last_job_dir, self).exec()

    def _cancel(self):
        if not self.job:
            return
        if QMessageBox.question(
            self, "Cancel scan?",
            "Stop PhotoRec? Files recovered so far and the session checkpoint will be kept.",
        ) != QMessageBox.Yes:
            return
        self.cancel_btn.setEnabled(False)
        self.state_pill.set("Cancelling…", "warn")
        self.job.cancel()

    def reject(self):
        if self.job and self.job.running:
            if QMessageBox.question(
                self, "Scan in progress",
                "Stop the PhotoRec scan and close this window? Files recovered so far will be kept.",
            ) != QMessageBox.Yes:
                return
            self.close_when_done = True
            self.cancel_btn.setEnabled(False)
            self.job.cancel()
            return
        self._wait_part_worker()
        super().reject()

    def closeEvent(self, event):
        if self.job and self.job.running:
            event.ignore()
            self.reject()
            return
        self._wait_part_worker()
        super().closeEvent(event)

    def _wait_part_worker(self):
        if self._part_worker and self._part_worker.isRunning():
            self._part_worker.wait(3000)
