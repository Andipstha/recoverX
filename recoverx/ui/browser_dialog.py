"""Recovered-file browser: virtualized thumbnail grid, ARW/JPG previews, inspector, and export."""

from __future__ import annotations

import collections
import os
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set

from PySide6.QtCore import (
    QAbstractListModel, QEvent, QModelIndex, QObject, QRect, QRunnable, QSize, Qt, QThread,
    QThreadPool, Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListView, QMessageBox, QProgressBar, QPushButton, QSplitter, QStackedWidget, QStyle,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

from ..browser import (
    ExportWorker, ImageMeta, RecoveredFile, SMALL_FILE_THRESHOLD, default_cache_dir,
    extract_metadata, get_preview_path, is_previewable, prune_thumb_cache, scan_recovered_folder,
)
from ..platform import is_macos, open_path, reveal_path
from ..utils import human_size
from .preview_dialog import PreviewDialog
from .styles import (
    ACCENT, ACCENT_HOVER, ACCENT_SOFT, BORDER, BORDER_STRONG, DARK_STYLE, MUTED, SUCCESS,
    SUCCESS_SOFT, SURFACE_2, SURFACE_3, TEXT, TEXT_DIM, WARNING, WARNING_SOFT,
)
from .widgets import Card, EmptyState, KeyValueGrid, Pill, label, overline, set_role

_CATEGORY_BADGE_COLORS = {
    "jpg": (ACCENT_SOFT, ACCENT_HOVER),
    "raw": ("#2C1F42", "#C49BFF"),
    "image": (SUCCESS_SOFT, SUCCESS),
    "video": (WARNING_SOFT, WARNING),
    "audio": ("#17323B", "#56CBE8"),
    "document": ("#252A36", TEXT_DIM),
    "other": ("#252A36", MUTED),
}


class _ScanWorker(QThread):
    finished = Signal(list)

    def __init__(self, folder: str):
        super().__init__()
        self.folder = folder

    def run(self):
        self.finished.emit(scan_recovered_folder(self.folder))


class _DateSortWorker(QThread):
    finished = Signal(dict)

    def __init__(self, files: List[RecoveredFile]):
        super().__init__()
        self.files = list(files)
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        out: Dict[str, ImageMeta] = {}
        for rf in self.files:
            if self._cancel.is_set():
                return
            out[rf.path] = extract_metadata(rf.path)
        self.finished.emit(out)


class _ThumbEmitter(QObject):
    loaded = Signal(str, QImage)


class _ThumbTask(QRunnable):
    def __init__(self, path: str, max_px: int, cache_dir: str, cancel_flag: threading.Event, emitter: _ThumbEmitter):
        super().__init__()
        self.path = path
        self.max_px = max_px
        self.cache_dir = cache_dir
        self.cancel_flag = cancel_flag
        self.emitter = emitter

    def run(self):
        if self.cancel_flag.is_set():
            return
        prev = get_preview_path(self.path, max_px=self.max_px, cache_dir=self.cache_dir)
        if self.cancel_flag.is_set():
            return
        img = QImage(prev) if prev else QImage()
        self.emitter.loaded.emit(self.path, img)


class _MetaEmitter(QObject):
    loaded = Signal(str, object, QImage)  # path, ImageMeta, inspector QImage


class _InspectorTask(QRunnable):
    def __init__(self, rf: RecoveredFile, cache_dir: str, cancel_flag: threading.Event, emitter: _MetaEmitter):
        super().__init__()
        self.rf = rf
        self.cache_dir = cache_dir
        self.cancel_flag = cancel_flag
        self.emitter = emitter

    def run(self):
        if self.cancel_flag.is_set():
            return
        meta = extract_metadata(self.rf.path)
        if self.cancel_flag.is_set():
            return
        qimg = QImage()
        if is_previewable(self.rf.ext):
            prev = get_preview_path(self.rf.path, max_px=640, cache_dir=self.cache_dir)
            if prev and not self.cancel_flag.is_set():
                qimg = QImage(prev)
        self.emitter.loaded.emit(self.rf.path, meta, qimg)


class _FileGridModel(QAbstractListModel):
    selection_changed = Signal()

    def __init__(self, cache_dir: str, parent=None):
        super().__init__(parent)
        self.cache_dir = cache_dir
        self.all_files: List[RecoveredFile] = []
        self.visible_files: List[RecoveredFile] = []
        self._row_by_path: Dict[str, int] = {}
        self.checked_paths: Set[str] = set()
        self.thumb_cache: "collections.OrderedDict[str, Optional[QPixmap]]" = collections.OrderedDict()
        self._pending: Set[str] = set()
        self._cancel_flag = threading.Event()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        self._emitter = _ThumbEmitter(self)
        self._emitter.loaded.connect(self._on_thumb_loaded)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.visible_files)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.visible_files)):
            return None
        rf = self.visible_files[index.row()]
        if role == Qt.DisplayRole:
            return rf.name
        if role == Qt.UserRole:
            return rf
        return None

    def file_at(self, row: int) -> Optional[RecoveredFile]:
        return self.visible_files[row] if 0 <= row < len(self.visible_files) else None

    def set_files(self, files: List[RecoveredFile]):
        self.beginResetModel()
        self.all_files = list(files)
        self.visible_files = list(files)
        self._row_by_path = {rf.path: i for i, rf in enumerate(self.visible_files)}
        self.checked_paths.clear()
        self.thumb_cache.clear()
        self._pending.clear()
        self.endResetModel()
        self.selection_changed.emit()

    def apply_filter(
        self,
        filter_key: str,
        search_text: str,
        hide_small: bool,
        sort_key: str,
        meta_cache: Dict[str, ImageMeta],
    ):
        q = search_text.strip().lower()
        items: List[RecoveredFile] = []
        for rf in self.all_files:
            if hide_small and rf.size < SMALL_FILE_THRESHOLD:
                continue
            if filter_key == "jpg" and rf.category != "jpg":
                continue
            elif filter_key == "raw" and rf.category != "raw":
                continue
            elif filter_key == "video" and rf.category != "video":
                continue
            elif filter_key == "other" and rf.category in ("jpg", "raw", "video"):
                continue
            if q and q not in rf.name.lower() and q not in rf.ext:
                continue
            items.append(rf)

        if sort_key == "size_desc":
            items.sort(key=lambda r: (-r.size, r.name.lower()))
        elif sort_key == "size_asc":
            items.sort(key=lambda r: (r.size, r.name.lower()))
        elif sort_key == "ext":
            items.sort(key=lambda r: (r.ext, r.name.lower()))
        elif sort_key == "date_desc":
            items.sort(key=lambda r: (
                meta_cache.get(r.path).date_taken if r.path in meta_cache and meta_cache[r.path].date_taken else "",
                r.name.lower(),
            ), reverse=True)
        else:
            items.sort(key=lambda r: r.name.lower())

        self.beginResetModel()
        self.visible_files = items
        self._row_by_path = {rf.path: i for i, rf in enumerate(self.visible_files)}
        self.endResetModel()

    def is_checked(self, path: str) -> bool:
        return path in self.checked_paths

    def toggle_checked(self, path: str):
        if path in self.checked_paths:
            self.checked_paths.remove(path)
        else:
            self.checked_paths.add(path)
        row = self._row_by_path.get(path)
        if row is not None:
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)
        self.selection_changed.emit()

    def set_checked_visible(self, checked: bool):
        if checked:
            for rf in self.visible_files:
                self.checked_paths.add(rf.path)
        else:
            self.checked_paths.clear()
        if self.visible_files:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.visible_files) - 1, 0))
        self.selection_changed.emit()

    def checked_files(self) -> List[RecoveredFile]:
        return [rf for rf in self.all_files if rf.path in self.checked_paths]

    def thumbnail_for(self, rf: RecoveredFile) -> Optional[QPixmap]:
        if rf.path in self.thumb_cache:
            pix = self.thumb_cache[rf.path]
            self.thumb_cache.move_to_end(rf.path)
            return pix
        if is_previewable(rf.ext) and rf.path not in self._pending and not self._cancel_flag.is_set():
            self._pending.add(rf.path)
            self._pool.start(_ThumbTask(rf.path, 240, self.cache_dir, self._cancel_flag, self._emitter))
        return None

    def _on_thumb_loaded(self, path: str, qimg: QImage):
        self._pending.discard(path)
        pix = QPixmap.fromImage(qimg) if not qimg.isNull() else None
        self.thumb_cache[path] = pix
        self.thumb_cache.move_to_end(path)
        if len(self.thumb_cache) > 2000:
            self.thumb_cache.popitem(last=False)
        row = self._row_by_path.get(path)
        if row is not None:
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)

    def shutdown(self):
        self._cancel_flag.set()
        self._pool.clear()
        self._pool.waitForDone(2000)


class _FileCardDelegate(QStyledItemDelegate):
    CARD_W = 176
    CARD_H = 194

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(self.CARD_W, self.CARD_H)

    @staticmethod
    def checkbox_rect(card_rect: QRect) -> QRect:
        return QRect(card_rect.left() + 14, card_rect.top() + 14, 22, 22)

    def paint(self, painter: QPainter, option, index: QModelIndex):
        rf: Optional[RecoveredFile] = index.data(Qt.UserRole)
        if rf is None:
            return
        model: _FileGridModel = index.model()  # type: ignore[assignment]
        checked = model.is_checked(rf.path)
        selected = bool(option.state & QStyle.State_Selected)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        card = option.rect.adjusted(2, 2, -2, -2)
        bg = QColor(ACCENT_SOFT if selected else SURFACE_2)
        border = QColor(ACCENT if selected else (SUCCESS if checked else BORDER))
        painter.setPen(QPen(border, 1.5 if (selected or checked) else 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(card, 10, 10)

        # Thumbnail viewport
        thumb_rect = QRect(card.left() + 8, card.top() + 8, card.width() - 16, 122)
        clip = QPainterPath()
        clip.addRoundedRect(thumb_rect, 7, 7)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(thumb_rect, QColor("#10131A"))

        pix = model.thumbnail_for(rf) if is_previewable(rf.ext) else None
        if pix is not None and not pix.isNull():
            scaled = pix.scaled(thumb_rect.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            x = thumb_rect.left() + (thumb_rect.width() - scaled.width()) // 2
            y = thumb_rect.top() + (thumb_rect.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        else:
            bg_hex, fg_hex = _CATEGORY_BADGE_COLORS.get(rf.category, ("#252A36", MUTED))
            badge = QRect(0, 0, 68, 30)
            badge.moveCenter(thumb_rect.center())
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg_hex))
            painter.drawRoundedRect(badge, 8, 8)
            painter.setPen(QColor(fg_hex))
            bfont = QFont(option.font)
            bfont.setPointSize(11)
            bfont.setBold(True)
            painter.setFont(bfont)
            painter.drawText(badge, Qt.AlignCenter, (rf.ext or "FILE").upper()[:6])
        painter.restore()

        # Selection checkbox badge
        cb = self.checkbox_rect(option.rect)
        painter.setPen(QPen(QColor(ACCENT if checked else BORDER_STRONG), 1.5))
        painter.setBrush(QColor(ACCENT if checked else "#B8111318"))
        painter.drawRoundedRect(cb, 6, 6)
        if checked:
            painter.setPen(QPen(QColor("#FFFFFF"), 2.0))
            cfont = QFont(option.font)
            cfont.setPointSize(12)
            cfont.setBold(True)
            painter.setFont(cfont)
            painter.drawText(cb, Qt.AlignCenter, "✓")

        # Filename & size
        name_rect = QRect(card.left() + 10, thumb_rect.bottom() + 8, card.width() - 20, 20)
        nfont = QFont(option.font)
        nfont.setPointSize(12)
        nfont.setBold(True)
        painter.setFont(nfont)
        painter.setPen(QColor(TEXT))
        elided = QFontMetrics(nfont).elidedText(rf.name, Qt.ElideMiddle, name_rect.width())
        painter.drawText(name_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        sub_rect = QRect(card.left() + 10, name_rect.bottom() + 2, card.width() - 20, 18)
        sfont = QFont(option.font)
        sfont.setPointSize(11)
        painter.setFont(sfont)
        painter.setPen(QColor(MUTED))
        ext_txt = rf.ext.upper() if rf.ext else "FILE"
        painter.drawText(sub_rect, Qt.AlignLeft | Qt.AlignVCenter, f"{human_size(rf.size)}  ·  {ext_txt}")

        painter.restore()

    def editorEvent(self, event, model, option, index: QModelIndex) -> bool:
        et = event.type()
        if et in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick):
            if self.checkbox_rect(option.rect).contains(event.pos()):
                if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    rf: Optional[RecoveredFile] = index.data(Qt.UserRole)
                    if rf is not None:
                        model.toggle_checked(rf.path)
                return True
        return False


class ExportDialog(QDialog):
    """Non-destructive export dialog with Flat / By type / By date organization and cancel."""

    def __init__(self, files: List[RecoveredFile], meta_cache: Dict[str, ImageMeta], parent=None):
        super().__init__(parent)
        self.files = files
        self.meta_cache = meta_cache
        self.worker: Optional[ExportWorker] = None
        self.dest_dir = str(Path.home() / "Desktop" / "RecoverX-Export")

        self.setWindowTitle("Export selected files")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.setFixedWidth(560)
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        total_bytes = sum(rf.size for rf in self.files)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(label("Export selected files", "heading"))
        titles.addWidget(label("Copies chosen files safely without modifying the recovered folder.", "muted", wrap=True))
        head.addLayout(titles, 1)
        head.addWidget(
            Pill(f"{len(self.files)} file{'s' if len(self.files) != 1 else ''}  ·  {human_size(total_bytes)}", "info"),
            0, Qt.AlignTop,
        )
        root.addLayout(head)

        card = Card(margins=(18, 16, 18, 16), spacing=10)
        card.add(label("Destination folder", "key"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.dest_line = QLineEdit(self.dest_dir)
        self.dest_line.setReadOnly(True)
        row.addWidget(self.dest_line, 1)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.setCursor(Qt.PointingHandCursor)
        self.browse_btn.clicked.connect(self._choose_dest)
        row.addWidget(self.browse_btn)
        card.add_layout(row)

        card.add(label("Folder organization", "key"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Flat folder (all files together)", "flat")
        self.mode_combo.addItem("By file type (JPG/, ARW/, MOV/…)", "by_type")
        self.mode_combo.addItem("By date taken (YYYY/YYYY-MM/ from EXIF)", "by_date")
        card.add(self.mode_combo)

        card.add(label(
            "Originals are never moved or deleted. Duplicate filenames are automatically renamed (_2, _3).",
            "small", wrap=True,
        ))
        root.addWidget(card)

        self.progress = QProgressBar()
        self.progress.setRange(0, max(1, len(self.files)))
        self.progress.setVisible(False)
        root.addWidget(self.progress)
        self.status_label = label("", "small", wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.open_btn = QPushButton("Open export folder")
        self.open_btn.clicked.connect(lambda: open_path(self.dest_dir))
        self.open_btn.setVisible(False)
        buttons.addWidget(self.open_btn)
        buttons.addStretch()
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.setVisible(False)
        self.export_btn = QPushButton("Export files  →")
        self.export_btn.setObjectName("primary")
        self.export_btn.clicked.connect(self._start)
        for b in (self.open_btn, self.close_btn, self.cancel_btn, self.export_btn):
            b.setMinimumHeight(38)
            b.setCursor(Qt.PointingHandCursor)
        buttons.addWidget(self.close_btn)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.export_btn)
        root.addLayout(buttons)

    def _choose_dest(self):
        path = QFileDialog.getExistingDirectory(self, "Choose export destination", self.dest_dir)
        if path:
            self.dest_dir = path
            self.dest_line.setText(path)

    def _start(self):
        self.browse_btn.setEnabled(False)
        self.mode_combo.setEnabled(False)
        self.export_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self.cancel_btn.setVisible(True)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        set_role(self.progress, None)
        self.status_label.setVisible(True)
        self.status_label.setText("Copying files…")
        set_role(self.status_label, None)

        mode = self.mode_combo.currentData()
        self.worker = ExportWorker(self.files, self.dest_dir, mode, self.meta_cache)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

    def _on_progress(self, done: int, total: int, name: str):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        if name:
            self.status_label.setText(f"Copying {done + 1} of {total}:  {name}")

    def _on_finished(self, res: dict):
        self.worker = None
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(True)
        self.browse_btn.setEnabled(True)
        self.mode_combo.setEnabled(True)
        copied = res.get("copied", 0)
        failed = res.get("failed", 0)
        cancelled = res.get("cancelled", False)
        self.open_btn.setVisible(copied > 0 and os.path.isdir(self.dest_dir))
        if cancelled:
            self.status_label.setText(f"Export cancelled after copying {copied} file(s).")
            set_role(self.status_label, "warn")
        elif failed:
            self.status_label.setText(f"Exported {copied} file(s); {failed} failed.")
            set_role(self.status_label, "warn")
        else:
            self.progress.setValue(self.progress.maximum())
            set_role(self.progress, "ok")
            self.status_label.setText(f"✓  Exported {copied} file(s) to {self.dest_dir}")
            set_role(self.status_label, "ok")

    def _cancel(self):
        if self.worker:
            self.cancel_btn.setEnabled(False)
            self.worker.cancel()

    def reject(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(3000)
        super().reject()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(3000)
        super().closeEvent(event)


class BrowserDialog(QDialog):
    """Browse recovered JPG/ARW/video/other files, inspect metadata, select, and export."""

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.cache_dir = default_cache_dir()
        self.meta_cache: Dict[str, ImageMeta] = {}
        self._active_filter = "all"
        self._scan_worker: Optional[_ScanWorker] = None
        self._date_worker: Optional[_DateSortWorker] = None
        self._insp_cancel = threading.Event()
        self._insp_pool = QThreadPool(self)
        self._insp_pool.setMaxThreadCount(2)
        self._insp_emitter = _MetaEmitter(self)
        self._insp_emitter.loaded.connect(self._on_inspector_loaded)
        self._current_rf: Optional[RecoveredFile] = None

        self.setWindowTitle("Recovered-file browser")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.resize(1240, 820)
        self.setMinimumSize(960, 640)

        self.model = _FileGridModel(self.cache_dir, self)
        self.model.selection_changed.connect(self._update_selection_ui)
        self._build()
        threading.Thread(target=prune_thumb_cache, args=(self.cache_dir,), daemon=True).start()
        self._scan_folder(folder)

    # ================================================================== UI
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(12)

        # Header
        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(label("Recovered-file browser", "heading"))
        self.folder_label = label(self.folder, "small", selectable=True)
        titles.addWidget(self.folder_label)
        head.addLayout(titles, 1)

        self.open_folder_btn = QPushButton("Open folder…")
        self.open_folder_btn.clicked.connect(self._choose_folder)
        self.export_btn = QPushButton("Export selected (0)  →")
        self.export_btn.setObjectName("primary")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self._open_export)
        for b in (self.open_folder_btn, self.export_btn):
            b.setMinimumHeight(38)
            b.setCursor(Qt.PointingHandCursor)
        head.addWidget(self.open_folder_btn)
        head.addWidget(self.export_btn)
        root.addLayout(head)

        # Filter bar
        fbar = QHBoxLayout()
        fbar.setSpacing(8)
        self.filter_chips: Dict[str, QPushButton] = {}
        for key, title in (
            ("all", "All"),
            ("jpg", "Photos (JPG)"),
            ("raw", "RAW (ARW…)"),
            ("video", "Video"),
            ("other", "Other"),
        ):
            chip = QPushButton(title)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setChecked(key == "all")
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _c=False, k=key: self._set_filter(k))
            self.filter_chips[key] = chip
            fbar.addWidget(chip)

        fbar.addStretch()
        self.search_line = QLineEdit()
        self.search_line.setPlaceholderText("Filter by filename…")
        self.search_line.setClearButtonEnabled(True)
        self.search_line.setFixedWidth(210)
        self.search_line.textChanged.connect(self._apply_filters)
        fbar.addWidget(self.search_line)

        self.hide_small_box = QCheckBox("Hide small (< 100 KB)")
        self.hide_small_box.setChecked(False)
        self.hide_small_box.toggled.connect(self._apply_filters)
        fbar.addWidget(self.hide_small_box)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Name (A–Z)", "name")
        self.sort_combo.addItem("Largest first", "size_desc")
        self.sort_combo.addItem("Smallest first", "size_asc")
        self.sort_combo.addItem("File type", "ext")
        self.sort_combo.addItem("Date taken (newest)", "date_desc")
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        fbar.addWidget(self.sort_combo)
        root.addLayout(fbar)

        # Selection bar
        sbar = QHBoxLayout()
        sbar.setSpacing(10)
        self.summary_label = label("Scanning folder…", "small")
        sbar.addWidget(self.summary_label)
        sbar.addStretch()
        self.select_all_btn = QPushButton("Select all visible")
        self.select_all_btn.setObjectName("ghost")
        self.select_all_btn.clicked.connect(lambda: self.model.set_checked_visible(True))
        self.clear_sel_btn = QPushButton("Clear selection")
        self.clear_sel_btn.setObjectName("ghost")
        self.clear_sel_btn.clicked.connect(lambda: self.model.set_checked_visible(False))
        for b in (self.select_all_btn, self.clear_sel_btn):
            b.setCursor(Qt.PointingHandCursor)
        sbar.addWidget(self.select_all_btn)
        sbar.addWidget(self.clear_sel_btn)
        root.addLayout(sbar)

        # Main splitter: Grid | Inspector
        splitter = QSplitter(Qt.Horizontal)

        left_card = Card(margins=(12, 12, 12, 12), spacing=0)
        self.grid_stack = QStackedWidget()
        self.empty_state = EmptyState("◫", "Scanning recovered files…", "")
        self.grid_view = QListView()
        self.grid_view.setModel(self.model)
        self.grid_view.setItemDelegate(_FileCardDelegate(self.grid_view))
        self.grid_view.setViewMode(QListView.IconMode)
        self.grid_view.setResizeMode(QListView.Adjust)
        self.grid_view.setMovement(QListView.Static)
        self.grid_view.setUniformItemSizes(True)
        self.grid_view.setSpacing(10)
        self.grid_view.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.grid_view.setSelectionMode(QListView.SingleSelection)
        self.grid_view.selectionModel().currentChanged.connect(self._on_current_changed)
        self.grid_view.doubleClicked.connect(self._on_double_click)
        self.grid_view.installEventFilter(self)

        self.grid_stack.addWidget(self.empty_state)
        self.grid_stack.addWidget(self.grid_view)
        left_card.add(self.grid_stack, 1)
        splitter.addWidget(left_card)

        # Right inspector
        insp = Card(margins=(18, 16, 18, 16), spacing=12)
        insp.setFixedWidth(340)
        insp.add(overline("Inspector"))

        self.insp_preview = QLabel("Select a file to inspect")
        self.insp_preview.setAlignment(Qt.AlignCenter)
        self.insp_preview.setFixedHeight(220)
        self.insp_preview.setStyleSheet("background: #10131A; border: 1px solid #262B36; border-radius: 10px; color: #8189A0;")
        insp.add(self.insp_preview)

        act1 = QHBoxLayout()
        act1.setSpacing(8)
        self.full_preview_btn = QPushButton("Full preview")
        self.full_preview_btn.setObjectName("primary")
        self.full_preview_btn.clicked.connect(self._open_current_preview)
        self.insp_select_btn = QPushButton("Select")
        self.insp_select_btn.setObjectName("chip")
        self.insp_select_btn.setCheckable(True)
        self.insp_select_btn.clicked.connect(self._toggle_current_checked)
        act1.addWidget(self.full_preview_btn, 3)
        act1.addWidget(self.insp_select_btn, 2)
        insp.add_layout(act1)

        act2 = QHBoxLayout()
        act2.setSpacing(8)
        self.finder_btn = QPushButton("Reveal in Finder" if is_macos() else "Show in Explorer")
        self.finder_btn.clicked.connect(self._reveal_current)
        self.open_ext_btn = QPushButton("Open")
        self.open_ext_btn.clicked.connect(self._open_current_external)
        act2.addWidget(self.finder_btn)
        act2.addWidget(self.open_ext_btn)
        insp.add_layout(act2)
        for b in (self.full_preview_btn, self.insp_select_btn, self.finder_btn, self.open_ext_btn):
            b.setMinimumHeight(34)
            b.setCursor(Qt.PointingHandCursor)
            b.setEnabled(False)

        self.insp_grid = KeyValueGrid([
            ("File", "—"),
            ("Type", "—"),
            ("Size", "—"),
            ("Dimensions", "—"),
            ("Date taken", "—"),
            ("Camera", "—"),
            ("Exposure", "—"),
            ("Folder", "—"),
        ])
        insp.add(self.insp_grid)
        insp.body.addStretch()
        splitter.addWidget(insp)

        splitter.setSizes([860, 340])
        root.addWidget(splitter, 1)

        # Bottom close row
        bot = QHBoxLayout()
        bot.addWidget(label("Tip: click the card checkbox or press Space to select files for export · double-click for full preview", "small"))
        bot.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setMinimumHeight(36)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        bot.addWidget(close_btn)
        root.addLayout(bot)

    # ================================================================== Scanning & Filtering
    def _choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose recovered files folder", self.folder)
        if path:
            self._scan_folder(path)

    def _scan_folder(self, folder: str):
        self.folder = folder
        self.folder_label.setText(folder)
        self.empty_state.set("Scanning recovered files…", "Indexing JPG, ARW, and other files.")
        self.grid_stack.setCurrentWidget(self.empty_state)
        self.summary_label.setText("Scanning folder…")
        self._clear_inspector()

        if self._scan_worker and self._scan_worker.isRunning():
            self._scan_worker.wait(2000)
        self._scan_worker = _ScanWorker(folder)
        self._scan_worker.finished.connect(self._on_scan_finished)
        self._scan_worker.start()

    def _on_scan_finished(self, files: List[RecoveredFile]):
        self.model.set_files(files)
        self._update_chip_counts()
        self._apply_filters()
        if self.model.rowCount() > 0:
            self.grid_view.setCurrentIndex(self.model.index(0, 0))

    def _update_chip_counts(self):
        counts = {"all": len(self.model.all_files), "jpg": 0, "raw": 0, "video": 0, "other": 0}
        for rf in self.model.all_files:
            if rf.category in ("jpg", "raw", "video"):
                counts[rf.category] += 1
            else:
                counts["other"] += 1
        labels = {
            "all": f"All ({counts['all']})",
            "jpg": f"Photos / JPG ({counts['jpg']})",
            "raw": f"RAW / ARW ({counts['raw']})",
            "video": f"Video ({counts['video']})",
            "other": f"Other ({counts['other']})",
        }
        for k, btn in self.filter_chips.items():
            btn.setText(labels[k])

    def _set_filter(self, key: str):
        self._active_filter = key
        for k, btn in self.filter_chips.items():
            btn.setChecked(k == key)
        self._apply_filters()

    def _on_sort_changed(self):
        sort_key = self.sort_combo.currentData()
        if sort_key == "date_desc" and len(self.meta_cache) < len(self.model.all_files):
            missing = [rf for rf in self.model.all_files if rf.path not in self.meta_cache and is_previewable(rf.ext)]
            if missing and not (self._date_worker and self._date_worker.isRunning()):
                self.summary_label.setText("Reading EXIF dates for sorting…")
                self._date_worker = _DateSortWorker(missing)
                self._date_worker.finished.connect(self._on_date_sort_ready)
                self._date_worker.start()
                return
        self._apply_filters()

    def _on_date_sort_ready(self, metas: Dict[str, ImageMeta]):
        self.meta_cache.update(metas)
        self._apply_filters()

    def _apply_filters(self):
        self.model.apply_filter(
            self._active_filter,
            self.search_line.text(),
            self.hide_small_box.isChecked(),
            self.sort_combo.currentData(),
            self.meta_cache,
        )
        if self.model.rowCount() == 0:
            if not self.model.all_files:
                self.empty_state.set("No recovered files found", "Choose another recovery folder or run PhotoRec first.")
            else:
                self.empty_state.set("No matching files", "Try clearing your filename search or filter toggles.")
            self.grid_stack.setCurrentWidget(self.empty_state)
            self._clear_inspector()
        else:
            self.grid_stack.setCurrentWidget(self.grid_view)
            if not self.grid_view.currentIndex().isValid():
                self.grid_view.setCurrentIndex(self.model.index(0, 0))
        self._update_selection_ui()

    def _update_selection_ui(self):
        vis = len(self.model.visible_files)
        tot = len(self.model.all_files)
        checked = self.model.checked_files()
        sel_bytes = sum(rf.size for rf in checked)
        self.summary_label.setText(
            f"Showing {vis} of {tot} file{'s' if tot != 1 else ''}"
            + (f"   ·   {len(checked)} selected ({human_size(sel_bytes)})" if checked else "")
        )
        self.export_btn.setText(f"Export selected ({len(checked)})  →")
        self.export_btn.setEnabled(len(checked) > 0)
        self.select_all_btn.setEnabled(vis > 0)
        self.clear_sel_btn.setEnabled(len(checked) > 0)
        if self._current_rf:
            c = self.model.is_checked(self._current_rf.path)
            self.insp_select_btn.setChecked(c)
            self.insp_select_btn.setText("✓ Selected" if c else "Select")

    # ================================================================== Inspector & Preview
    def _clear_inspector(self):
        self._current_rf = None
        self.insp_preview.setPixmap(QPixmap())
        self.insp_preview.setText("Select a file to inspect")
        for b in (self.full_preview_btn, self.insp_select_btn, self.finder_btn, self.open_ext_btn):
            b.setEnabled(False)
        for key in ("File", "Type", "Size", "Dimensions", "Date taken", "Camera", "Exposure", "Folder"):
            self.insp_grid.set_value(key, "—")

    def _on_current_changed(self, current: QModelIndex, _previous: QModelIndex):
        if not current.isValid():
            self._clear_inspector()
            return
        rf = self.model.file_at(current.row())
        if rf is None:
            self._clear_inspector()
            return
        self._current_rf = rf
        for b in (self.full_preview_btn, self.insp_select_btn, self.finder_btn, self.open_ext_btn):
            b.setEnabled(True)
        checked = self.model.is_checked(rf.path)
        self.insp_select_btn.setChecked(checked)
        self.insp_select_btn.setText("✓ Selected" if checked else "Select")

        self.insp_grid.set_value("File", rf.name)
        self.insp_grid.set_value("Type", rf.ext.upper() if rf.ext else "File")
        self.insp_grid.set_value("Size", f"{human_size(rf.size)} ({rf.size:,} B)")
        self.insp_grid.set_value("Folder", rf.rel_dir or ".")

        cached_meta = self.meta_cache.get(rf.path)
        if cached_meta:
            self._fill_meta_fields(cached_meta)
        else:
            for k in ("Dimensions", "Date taken", "Camera", "Exposure"):
                self.insp_grid.set_value(k, "…" if is_previewable(rf.ext) else "—")

        if is_previewable(rf.ext):
            thumb = self.model.thumb_cache.get(rf.path)
            if thumb and not thumb.isNull():
                self._set_insp_pixmap(thumb)
            else:
                self.insp_preview.setPixmap(QPixmap())
                self.insp_preview.setText("Loading preview…")
        else:
            self.insp_preview.setPixmap(QPixmap())
            self.insp_preview.setText(f"{rf.ext.upper() or 'FILE'}\n{human_size(rf.size)}")

        self._insp_pool.start(_InspectorTask(rf, self.cache_dir, self._insp_cancel, self._insp_emitter))

    def _fill_meta_fields(self, meta: ImageMeta):
        self.insp_grid.set_value("Dimensions", f"{meta.width} × {meta.height}" if meta.width and meta.height else "—")
        self.insp_grid.set_value("Date taken", meta.date_taken or "—")
        self.insp_grid.set_value("Camera", meta.camera or "—")
        self.insp_grid.set_value("Exposure", meta.exposure or "—")

    def _set_insp_pixmap(self, pix: QPixmap):
        target = QSize(self.insp_preview.width() - 12, self.insp_preview.height() - 12)
        scaled = pix.scaled(target, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.insp_preview.setPixmap(scaled)

    def _on_inspector_loaded(self, path: str, meta: ImageMeta, qimg: QImage):
        self.meta_cache[path] = meta
        if not self._current_rf or self._current_rf.path != path:
            return
        self._fill_meta_fields(meta)
        if not qimg.isNull():
            self._set_insp_pixmap(QPixmap.fromImage(qimg))

    def _toggle_current_checked(self):
        if self._current_rf:
            self.model.toggle_checked(self._current_rf.path)

    def _on_double_click(self, index: QModelIndex):
        if index.isValid():
            self._open_preview_at(index.row())

    def _open_current_preview(self):
        idx = self.grid_view.currentIndex()
        if idx.isValid():
            self._open_preview_at(idx.row())

    def _open_preview_at(self, row: int):
        if not self.model.visible_files:
            return
        dlg = PreviewDialog(
            self.model.visible_files,
            row,
            self.model.checked_paths,
            self.model.toggle_checked,
            self.cache_dir,
            self,
        )
        dlg.exec()

    def _reveal_current(self):
        if self._current_rf:
            reveal_path(self._current_rf.path)

    def _open_current_external(self):
        if self._current_rf:
            open_path(self._current_rf.path)

    def eventFilter(self, obj, event):
        if obj is self.grid_view and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space:
            self._toggle_current_checked()
            return True
        return super().eventFilter(obj, event)

    # ================================================================== Export & Shutdown
    def _open_export(self):
        chosen = self.model.checked_files()
        if not chosen:
            QMessageBox.information(self, "Nothing selected", "Check one or more files to export.")
            return
        dlg = ExportDialog(chosen, self.meta_cache, self)
        dlg.exec()

    def _shutdown_workers(self):
        self._insp_cancel.set()
        self._insp_pool.clear()
        self._insp_pool.waitForDone(2000)
        self.model.shutdown()
        if self._scan_worker and self._scan_worker.isRunning():
            self._scan_worker.wait(2000)
        if self._date_worker and self._date_worker.isRunning():
            self._date_worker.cancel()
            self._date_worker.wait(2000)

    def reject(self):
        self._shutdown_workers()
        super().reject()

    def closeEvent(self, event):
        self._shutdown_workers()
        super().closeEvent(event)
