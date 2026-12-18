"""Recovered-file scanning, JPEG/ARW thumbnailing, EXIF extraction, and safe export."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import struct
import tempfile
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageOps
from PySide6.QtCore import QThread, Signal

from .platform import render_raw_fallback

STANDARD_IMAGE_EXTS = frozenset({"jpg", "jpeg", "png", "gif", "bmp", "webp", "tif", "tiff"})
RAW_IMAGE_EXTS = frozenset({"arw", "cr2", "cr3", "nef", "dng", "raf", "orf", "rw2", "pef", "srw", "heic", "heif"})
VIDEO_EXTS = frozenset({"mov", "mp4", "m4v", "avi", "mkv", "mpg", "mpeg", "m2ts", "mts", "wmv"})
AUDIO_EXTS = frozenset({"mp3", "wav", "flac", "aif", "aiff", "m4a", "ogg"})
DOC_EXTS = frozenset({"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "zip", "rar", "7z", "sqlite"})

SMALL_FILE_THRESHOLD = 100 * 1024
THUMB_CACHE_MAX_BYTES = 250 * 1024 * 1024
_IGNORED_NAMES = frozenset({"report.xml", "photorec.log", "photorec.ses", "job.json", ".DS_Store"})
_IGNORED_SUFFIXES = (".sha256", ".log.json", ".partial")

# TIFF tag constants for embedded JPEG preview extraction (Sony ARW, CR2, NEF, DNG, etc.)
_TIFF_TYPES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
_TAG_STRIP_OFFSETS = 0x0111
_TAG_STRIP_COUNTS = 0x0117
_TAG_SUB_IFDS = 0x014A
_TAG_JPEG_OFFSET = 0x0201
_TAG_JPEG_LENGTH = 0x0202
_TAG_EXIF_IFD = 0x8769


@dataclass(frozen=True)
class RecoveredFile:
    path: str
    name: str
    ext: str
    size: int
    mtime: float
    category: str
    rel_dir: str


@dataclass(frozen=True)
class ImageMeta:
    width: Optional[int] = None
    height: Optional[int] = None
    date_taken: Optional[str] = None
    date_ym: Optional[Tuple[str, str]] = None
    camera: Optional[str] = None
    exposure: Optional[str] = None


def category_for_ext(ext: str) -> str:
    e = ext.lower().lstrip(".")
    if e in ("jpg", "jpeg"):
        return "jpg"
    if e in RAW_IMAGE_EXTS:
        return "raw"
    if e in STANDARD_IMAGE_EXTS:
        return "image"
    if e in VIDEO_EXTS:
        return "video"
    if e in AUDIO_EXTS:
        return "audio"
    if e in DOC_EXTS:
        return "document"
    return "other"


def is_previewable(ext: str) -> bool:
    e = ext.lower().lstrip(".")
    return e in STANDARD_IMAGE_EXTS or e in RAW_IMAGE_EXTS


def scan_recovered_folder(folder: str) -> List[RecoveredFile]:
    """Walk `folder` and return recovered files, ignoring hidden items and RecoverX/PhotoRec metadata."""
    if not folder or not os.path.isdir(folder):
        return []
    results: List[RecoveredFile] = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rel = os.path.relpath(root, folder)
        rel_dir = "" if rel == "." else rel
        for name in files:
            if name.startswith(".") or name in _IGNORED_NAMES or name.endswith(_IGNORED_SUFFIXES):
                continue
            full = os.path.join(root, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            if not os.path.isfile(full):
                continue
            _, ext = os.path.splitext(name)
            clean_ext = ext.lstrip(".").lower()
            results.append(RecoveredFile(
                path=full,
                name=name,
                ext=clean_ext,
                size=st.st_size,
                mtime=st.st_mtime,
                category=category_for_ext(clean_ext),
                rel_dir=rel_dir,
            ))
    results.sort(key=lambda rf: rf.name.lower())
    return results


def _read_tiff_ints(fh, endian: str, typ: int, count: int, val_bytes: bytes, file_size: int) -> List[int]:
    unit = _TIFF_TYPES.get(typ)
    if not unit or count <= 0 or count > 64:
        return []
    total = unit * count
    if total <= 4:
        raw = val_bytes[:total]
    else:
        (offset,) = struct.unpack(endian + "I", val_bytes)
        if offset < 0 or offset + total > file_size:
            return []
        fh.seek(offset)
        raw = fh.read(total)
        if len(raw) != total:
            return []
    fmt_char = {1: "B", 2: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 13: "I"}.get(typ)
    if not fmt_char:
        return []
    return list(struct.unpack(endian + (fmt_char * count), raw))


def extract_embedded_jpeg(path: str) -> Optional[bytes]:
    """Extract the largest embedded JPEG preview from a TIFF-based RAW file (ARW, CR2, NEF, DNG, etc.)."""
    try:
        file_size = os.path.getsize(path)
        if file_size < 16:
            return None
        with open(path, "rb") as fh:
            hdr = fh.read(8)
            if len(hdr) < 8:
                return None
            if hdr[:2] == b"II":
                endian = "<"
            elif hdr[:2] == b"MM":
                endian = ">"
            else:
                return None
            magic, first_ifd = struct.unpack(endian + "HI", hdr[2:8])
            if magic != 42:
                return None

            queue = [first_ifd]
            visited = set()
            candidates: List[Tuple[int, int]] = []  # (length, offset)

            while queue and len(visited) < 32:
                ifd_off = queue.pop(0)
                if ifd_off <= 0 or ifd_off in visited or ifd_off + 2 > file_size:
                    continue
                visited.add(ifd_off)
                fh.seek(ifd_off)
                cnt_raw = fh.read(2)
                if len(cnt_raw) < 2:
                    continue
                (num_entries,) = struct.unpack(endian + "H", cnt_raw)
                if num_entries <= 0 or num_entries > 512 or ifd_off + 2 + num_entries * 12 + 4 > file_size:
                    continue
                entries_raw = fh.read(num_entries * 12)
                next_raw = fh.read(4)
                if len(entries_raw) != num_entries * 12 or len(next_raw) != 4:
                    continue
                (next_ifd,) = struct.unpack(endian + "I", next_raw)
                if next_ifd:
                    queue.append(next_ifd)

                tags: Dict[int, Tuple[int, int, bytes]] = {}
                for i in range(num_entries):
                    tag, typ, count = struct.unpack_from(endian + "HHI", entries_raw, i * 12)
                    val_bytes = entries_raw[i * 12 + 8 : i * 12 + 12]
                    tags[tag] = (typ, count, val_bytes)

                if _TAG_SUB_IFDS in tags:
                    typ, count, vb = tags[_TAG_SUB_IFDS]
                    queue.extend(_read_tiff_ints(fh, endian, typ, count, vb, file_size))
                if _TAG_EXIF_IFD in tags:
                    typ, count, vb = tags[_TAG_EXIF_IFD]
                    queue.extend(_read_tiff_ints(fh, endian, typ, count, vb, file_size))

                for off_tag, len_tag in ((_TAG_JPEG_OFFSET, _TAG_JPEG_LENGTH), (_TAG_STRIP_OFFSETS, _TAG_STRIP_COUNTS)):
                    if off_tag in tags and len_tag in tags:
                        offs = _read_tiff_ints(fh, endian, *tags[off_tag], file_size)
                        lens = _read_tiff_ints(fh, endian, *tags[len_tag], file_size)
                        if len(offs) == 1 and len(lens) == 1:
                            off, length = offs[0], lens[0]
                            if off > 0 and length >= 2048 and off + length <= file_size:
                                fh.seek(off)
                                if fh.read(3) == b"\xff\xd8\xff":
                                    candidates.append((length, off))

            if not candidates:
                return None
            length, off = max(candidates)
            fh.seek(off)
            blob = fh.read(length)
            return blob if len(blob) == length else None
    except OSError:
        return None


def _parse_exif_date(raw: object) -> Tuple[Optional[str], Optional[Tuple[str, str]]]:
    if not raw or not isinstance(raw, str):
        return None, None
    s = raw.strip().rstrip("\x00")
    if len(s) >= 10 and s[4] == ":" and s[7] == ":":
        date_part = s[:10].replace(":", "-")
        yyyy, mm = date_part[:4], date_part[5:7]
        if yyyy.isdigit() and mm.isdigit():
            display = f"{date_part}{s[10:]}" if len(s) > 10 else date_part
            return display, (yyyy, f"{yyyy}-{mm}")
    return s or None, None


def _format_ratio(val: object) -> Optional[float]:
    try:
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def extract_metadata(path: str) -> ImageMeta:
    """Extract dimensions and EXIF capture info for a standard or RAW image. Never raises."""
    _, ext = os.path.splitext(path)
    if not is_previewable(ext):
        return ImageMeta()

    img = None
    try:
        width = height = None
        exif = None
        try:
            img = Image.open(path)
            width, height = img.size
            exif = img.getexif()
        except Exception:
            with open(path, "rb") as fh:
                head = fh.read(2 * 1024 * 1024)
            if head[:2] in (b"II", b"MM"):
                try:
                    ex = Image.Exif()
                    ex.load(head)
                    exif = ex
                except Exception:
                    exif = None
            if exif is None:
                blob = extract_embedded_jpeg(path)
                if not blob:
                    return ImageMeta()
                img = Image.open(io.BytesIO(blob))
                width, height = img.size
                exif = img.getexif()

        sub = {}
        try:
            sub = exif.get_ifd(_TAG_EXIF_IFD) or {}
        except Exception:
            sub = {}

        ex_w = sub.get(40962) or exif.get(256)
        ex_h = sub.get(40963) or exif.get(257)
        if isinstance(ex_w, int) and isinstance(ex_h, int) and (
            width is None or height is None or (ex_w > width and ex_h > height)
        ):
            width, height = ex_w, ex_h
        if width is None or height is None:
            blob = extract_embedded_jpeg(path)
            if blob:
                with Image.open(io.BytesIO(blob)) as bim:
                    width, height = bim.size

        raw_date = sub.get(36867) or sub.get(36868) or exif.get(306)
        date_taken, date_ym = _parse_exif_date(raw_date)

        make = str(exif.get(271) or "").strip().rstrip("\x00")
        model = str(exif.get(272) or "").strip().rstrip("\x00")
        if make and model and model.lower().startswith(make.lower()):
            camera = model
        elif make and model:
            camera = f"{make} {model}"
        else:
            camera = model or make or None

        exp_parts = []
        fnum = _format_ratio(sub.get(33437))
        if fnum and fnum > 0:
            exp_parts.append(f"f/{fnum:.1f}" if fnum % 1 else f"f/{int(fnum)}")
        etime = _format_ratio(sub.get(33434))
        if etime and etime > 0:
            if etime < 1:
                exp_parts.append(f"1/{round(1 / etime)}s")
            else:
                exp_parts.append(f"{etime:g}s")
        iso = sub.get(34855)
        if isinstance(iso, (list, tuple)) and iso:
            iso = iso[0]
        if isinstance(iso, int) and iso > 0:
            exp_parts.append(f"ISO {iso}")

        return ImageMeta(
            width=width,
            height=height,
            date_taken=date_taken,
            date_ym=date_ym,
            camera=camera,
            exposure=" · ".join(exp_parts) if exp_parts else None,
        )
    except Exception:
        return ImageMeta()
    finally:
        if img is not None:
            try:
                img.close()
            except Exception:
                pass


def default_cache_dir() -> str:
    d = os.path.join(tempfile.gettempdir(), "recoverx-thumbs")
    os.makedirs(d, exist_ok=True)
    return d


def prune_thumb_cache(cache_dir: Optional[str] = None, max_bytes: int = THUMB_CACHE_MAX_BYTES) -> int:
    """Evict oldest cached `.jpg` thumbnails when total size exceeds `max_bytes`. Returns deleted count."""
    cdir = cache_dir or default_cache_dir()
    if max_bytes <= 0 or not os.path.isdir(cdir):
        return 0
    entries = []
    total = 0
    try:
        with os.scandir(cdir) as it:
            for entry in it:
                if not entry.name.endswith(".jpg") or not entry.is_file():
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, entry.path))
                total += st.st_size
    except OSError:
        return 0

    if total <= max_bytes:
        return 0

    target = int(max_bytes * 0.8)
    entries.sort(key=lambda item: item[0])
    removed = 0
    for _mtime, size, path in entries:
        if total <= target:
            break
        try:
            os.remove(path)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def _save_pillow_jpeg(img: Image.Image, max_px: int, tmp_path: str) -> None:
    try:
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
        img.save(tmp_path, format="JPEG", quality=86)
    finally:
        try:
            img.close()
        except Exception:
            pass


def get_preview_path(path: str, max_px: int = 240, cache_dir: Optional[str] = None) -> Optional[str]:
    """Return path to a cached JPEG thumbnail/preview for `path`, generating it atomically if missing."""
    _, ext = os.path.splitext(path)
    clean_ext = ext.lstrip(".").lower()
    if not is_previewable(clean_ext):
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None

    cdir = cache_dir or default_cache_dir()
    os.makedirs(cdir, exist_ok=True)
    key = hashlib.sha1(f"{os.path.realpath(path)}|{st.st_size}|{st.st_mtime_ns}|{max_px}".encode()).hexdigest()
    cache_path = os.path.join(cdir, f"{key}.jpg")
    if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 0:
        return cache_path

    tmp_path = f"{cache_path}.{threading.get_ident()}.tmp.jpg"
    try:
        rendered = False
        if clean_ext in RAW_IMAGE_EXTS:
            blob = extract_embedded_jpeg(path)
            if blob:
                try:
                    img = Image.open(io.BytesIO(blob))
                    if max_px <= 640 or max(img.size) >= max_px // 2:
                        _save_pillow_jpeg(img, max_px, tmp_path)
                        rendered = True
                    else:
                        img.close()
                except Exception:
                    rendered = False
            if not rendered:
                rendered = render_raw_fallback(path, max_px, tmp_path)
        else:
            img = Image.open(path)
            _save_pillow_jpeg(img, max_px, tmp_path)
            rendered = True

        if rendered and os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 0:
            os.replace(tmp_path, cache_path)
            return cache_path
    except Exception:
        pass
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return None


def unique_dest_path(folder: str, filename: str) -> str:
    """Return a non-colliding file path inside `folder` by appending _2, _3, ... if needed."""
    candidate = os.path.join(folder, filename)
    if not os.path.lexists(candidate):
        return candidate
    stem, ext = os.path.splitext(filename)
    idx = 2
    while True:
        candidate = os.path.join(folder, f"{stem}_{idx}{ext}")
        if not os.path.lexists(candidate):
            return candidate
        idx += 1


def export_subfolder(rf: RecoveredFile, mode: str, meta_cache: Optional[Dict[str, ImageMeta]] = None) -> str:
    if mode == "by_type":
        return rf.ext.upper() if rf.ext else "OTHER"
    if mode == "by_date":
        meta = (meta_cache or {}).get(rf.path)
        if meta is None:
            meta = extract_metadata(rf.path)
            if meta_cache is not None:
                meta_cache[rf.path] = meta
        if meta.date_ym:
            return os.path.join(meta.date_ym[0], meta.date_ym[1])
        return "Unknown Date"
    return ""


def export_file(rf: RecoveredFile, dest_dir: str, mode: str = "flat", meta_cache: Optional[Dict[str, ImageMeta]] = None) -> str:
    """Copy a single RecoveredFile safely to `dest_dir`. Returns destination path."""
    sub = export_subfolder(rf, mode, meta_cache)
    target_dir = os.path.join(dest_dir, sub) if sub else dest_dir
    os.makedirs(target_dir, exist_ok=True)
    target = unique_dest_path(target_dir, rf.name)
    shutil.copy2(rf.path, target)
    return target


class ExportWorker(QThread):
    """Copies selected recovered files non-destructively to a destination folder."""

    progress = Signal(int, int, str)
    finished = Signal(dict)

    def __init__(
        self,
        files: List[RecoveredFile],
        dest_dir: str,
        mode: str = "flat",
        meta_cache: Optional[Dict[str, ImageMeta]] = None,
    ):
        super().__init__()
        self.files = list(files)
        self.dest_dir = dest_dir
        self.mode = mode
        self.meta_cache = dict(meta_cache) if meta_cache else {}
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()

    def run(self):
        total = len(self.files)
        copied = 0
        failed = 0
        errors: List[str] = []
        os.makedirs(self.dest_dir, exist_ok=True)

        for idx, rf in enumerate(self.files, 1):
            if self._cancel_event.is_set():
                self.finished.emit({
                    "copied": copied,
                    "failed": failed,
                    "errors": errors[:20],
                    "cancelled": True,
                    "dest_dir": self.dest_dir,
                })
                return
            self.progress.emit(idx - 1, total, rf.name)
            try:
                export_file(rf, self.dest_dir, self.mode, self.meta_cache)
                copied += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                errors.append(f"{rf.name}: {exc}")
        self.progress.emit(total, total, "")
        self.finished.emit({
            "copied": copied,
            "failed": failed,
            "errors": errors[:20],
            "cancelled": False,
            "dest_dir": self.dest_dir,
        })
