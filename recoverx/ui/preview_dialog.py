"""Full-size preview dialog with zoom, prev/next navigation, EXIF summary, and export toggle."""

from __future__ import annotations

from typing import Callable, List, Optional, Set

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..browser import ImageMeta, RecoveredFile, extract_metadata, get_preview_path, is_previewable
from ..platform import is_macos, open_path, reveal_path
from ..utils import human_size
from .styles import DARK_STYLE
from .widgets import Pill, label


class _PreviewLoadWorker(QThread):
    loaded = Signal(str, QImage, object)  # path, image, ImageMeta

    def __init__(self, rf: RecoveredFile, cache_dir: str):
        super().__init__()
        self.rf = rf
        self.cache_dir = cache_dir

    def run(self):
        meta = extract_metadata(self.rf.path)
        qimg = QImage()
        if is_previewable(self.rf.ext):
            prev = get_preview_path(self.rf.path, max_px=1920, cache_dir=self.cache_dir)
            if prev:
                qimg = QImage(prev)
        self.loaded.emit(self.rf.path, qimg, meta)


class PreviewDialog(QDialog):
    def __init__(
        self,
        files: List[RecoveredFile],
        index: int,
        selected_paths: Set[str],
        on_toggle_select: Callable[[str], None],
        cache_dir: str,
        parent=None,
    ):
        super().__init__(parent)
        self.files = files
        self.index = max(0, min(index, len(files) - 1))
        self.selected_paths = selected_paths
        self.on_toggle_select = on_toggle_select
        self.cache_dir = cache_dir
        self._pixmap: Optional[QPixmap] = None
        self._zoom: Optional[float] = None  # None = Fit to viewport
        self._worker: Optional[_PreviewLoadWorker] = None
        self._stale_workers: List[_PreviewLoadWorker] = []

        self.setWindowTitle("Preview")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.resize(1040, 760)
        self.setMinimumSize(760, 560)
        self._build()
        self._load_current()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Top toolbar
        top = QHBoxLayout()
        top.setSpacing(10)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self.name_label = label("", "cardTitle")
        self.index_label = label("", "small")
        title_box.addWidget(self.name_label)
        title_box.addWidget(self.index_label)
        top.addLayout(title_box, 1)

        self.info_pill = Pill("")
        top.addWidget(self.info_pill)

        self.zoom_out_btn = QPushButton("−")
        self.zoom_fit_btn = QPushButton("Fit")
        self.zoom_100_btn = QPushButton("100%")
        self.zoom_in_btn = QPushButton("+")
        for btn, fn in (
            (self.zoom_out_btn, lambda: self._step_zoom(0.8)),
            (self.zoom_fit_btn, self._fit_zoom),
            (self.zoom_100_btn, lambda: self._set_zoom(1.0)),
            (self.zoom_in_btn, lambda: self._step_zoom(1.25)),
        ):
            btn.setObjectName("ghost")
            btn.setMinimumHeight(34)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(fn)
            top.addWidget(btn)

        self.select_btn = QPushButton("Select for export")
        self.select_btn.setCheckable(True)
        self.select_btn.setObjectName("chip")
        self.select_btn.setMinimumHeight(34)
        self.select_btn.setCursor(Qt.PointingHandCursor)
        self.select_btn.clicked.connect(self._toggle_current_select)
        top.addWidget(self.select_btn)
        root.addLayout(top)

        # Center preview viewport
        frame = QFrame()
        frame.setObjectName("subcard")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.setStyleSheet("QScrollArea { background: #0B0D12; border-radius: 10px; }")
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet("background: transparent; color: #8189A0;")
        self.scroll.setWidget(self.image_label)
        fl.addWidget(self.scroll)
        root.addWidget(frame, 1)

        # Metadata line
        self.meta_label = label("", "small", wrap=True, selectable=True)
        root.addWidget(self.meta_label)

        # Bottom navigation & actions
        bot = QHBoxLayout()
        bot.setSpacing(10)
        self.prev_btn = QPushButton("←  Previous")
        self.next_btn = QPushButton("Next  →")
        self.prev_btn.clicked.connect(lambda: self._step_file(-1))
        self.next_btn.clicked.connect(lambda: self._step_file(1))
        bot.addWidget(self.prev_btn)
        bot.addWidget(self.next_btn)
        bot.addStretch()

        self.finder_btn = QPushButton("Reveal in Finder" if is_macos() else "Show in Explorer")
        self.finder_btn.clicked.connect(self._reveal_in_finder)
        self.open_btn = QPushButton("Open in Preview" if is_macos() else "Open externally")
        self.open_btn.clicked.connect(self._open_externally)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        for b in (self.prev_btn, self.next_btn, self.finder_btn, self.open_btn, self.close_btn):
            b.setMinimumHeight(36)
            b.setCursor(Qt.PointingHandCursor)
        bot.addWidget(self.finder_btn)
        bot.addWidget(self.open_btn)
        bot.addWidget(self.close_btn)
        root.addLayout(bot)

    def _current_file(self) -> RecoveredFile:
        return self.files[self.index]

    def _update_select_btn(self):
        rf = self._current_file()
        checked = rf.path in self.selected_paths
        self.select_btn.setChecked(checked)
        self.select_btn.setText("✓  Selected for export" if checked else "Select for export")

    def _toggle_current_select(self):
        rf = self._current_file()
        self.on_toggle_select(rf.path)
        self._update_select_btn()

    def _step_file(self, delta: int):
        new_idx = self.index + delta
        if 0 <= new_idx < len(self.files):
            self.index = new_idx
            self._load_current()

    def _load_current(self):
        rf = self._current_file()
        self.setWindowTitle(f"Preview — {rf.name}")
        self.name_label.setText(rf.name)
        self.index_label.setText(f"{self.index + 1} of {len(self.files)}")
        self.info_pill.set(f"{rf.ext.upper() or 'FILE'}  ·  {human_size(rf.size)}")
        self.prev_btn.setEnabled(self.index > 0)
        self.next_btn.setEnabled(self.index + 1 < len(self.files))
        self._update_select_btn()

        self._pixmap = None
        self._zoom = None
        can_img = is_previewable(rf.ext)
        for b in (self.zoom_out_btn, self.zoom_fit_btn, self.zoom_100_btn, self.zoom_in_btn):
            b.setEnabled(can_img)
        self.open_btn.setText(("Open in Preview" if is_macos() else "Open externally") if can_img else "Open externally")

        if can_img:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("Loading preview…")
            self.meta_label.setText("Reading metadata…")
        else:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(
                f"{rf.ext.upper() or 'FILE'}\n\n{human_size(rf.size)}\n\n"
                "Inline preview is available for photos and RAW images.\nUse 'Open externally' to open this file."
            )
            self.meta_label.setText(f"Path: {rf.path}")

        if self._worker and self._worker.isRunning():
            self._stale_workers.append(self._worker)
        self._worker = _PreviewLoadWorker(rf, self.cache_dir)
        self._worker.loaded.connect(self._on_loaded)
        self._worker.start()

    def _on_loaded(self, path: str, qimg: QImage, meta: ImageMeta):
        self._stale_workers = [w for w in self._stale_workers if w.isRunning()]
        if path != self._current_file().path:
            return
        if is_previewable(self._current_file().ext):
            if not qimg.isNull():
                self._pixmap = QPixmap.fromImage(qimg)
                self._render_pixmap()
            else:
                self.image_label.setPixmap(QPixmap())
                self.image_label.setText("Could not decode preview for this file.")

        parts = []
        if meta.width and meta.height:
            parts.append(f"{meta.width} × {meta.height}")
        if meta.date_taken:
            parts.append(meta.date_taken)
        if meta.camera:
            parts.append(meta.camera)
        if meta.exposure:
            parts.append(meta.exposure)
        self.meta_label.setText("   ·   ".join(parts) if parts else f"Path: {path}")

    def _render_pixmap(self):
        if not self._pixmap or self._pixmap.isNull():
            return
        if self._zoom is None:
            vp = self.scroll.viewport().size()
            w = max(200, vp.width() - 24)
            h = max(200, vp.height() - 24)
            scaled = self._pixmap.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        else:
            w = max(64, int(self._pixmap.width() * self._zoom))
            h = max(64, int(self._pixmap.height() * self._zoom))
            scaled = self._pixmap.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.image_label.setPixmap(scaled)
        self.image_label.resize(scaled.size())

    def _fit_zoom(self):
        self._zoom = None
        self._render_pixmap()

    def _set_zoom(self, factor: float):
        if not self._pixmap:
            return
        self._zoom = max(0.1, min(4.0, factor))
        self._render_pixmap()

    def _step_zoom(self, mult: float):
        if not self._pixmap:
            return
        if self._zoom is None:
            vp = self.scroll.viewport().size()
            base = min(
                max(0.1, (vp.width() - 24) / max(1, self._pixmap.width())),
                max(0.1, (vp.height() - 24) / max(1, self._pixmap.height())),
                1.0,
            )
            self._zoom = max(0.1, min(4.0, base * mult))
        else:
            self._zoom = max(0.1, min(4.0, self._zoom * mult))
        self._render_pixmap()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._zoom is None and self._pixmap:
            self._render_pixmap()

    def keyPressEvent(self, event):
        k = event.key()
        if k == Qt.Key_Left:
            self._step_file(-1)
        elif k == Qt.Key_Right:
            self._step_file(1)
        elif k == Qt.Key_Space:
            self._toggle_current_select()
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self._step_zoom(1.25)
        elif k == Qt.Key_Minus:
            self._step_zoom(0.8)
        elif k == Qt.Key_0:
            self._fit_zoom()
        elif k == Qt.Key_Escape:
            self.accept()
        else:
            super().keyPressEvent(event)

    def _reveal_in_finder(self):
        reveal_path(self._current_file().path)

    def _open_externally(self):
        open_path(self._current_file().path)

    def _wait_workers(self):
        for w in [self._worker, *self._stale_workers]:
            if w is not None and w.isRunning():
                w.wait(2000)

    def reject(self):
        self._wait_workers()
        super().reject()

    def closeEvent(self, event):
        self._wait_workers()
        super().closeEvent(event)
