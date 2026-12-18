"""PhotoRec job orchestration: format catalog, partition probing, live PTY progress, and resume."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Tuple

try:
    import fcntl
    import pty
    import termios
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]

from PySide6.QtCore import QObject, QTimer, Signal

from .platform import find_tool, is_macos, is_windows
from .utils import human_size

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Za-z0-9]|\x1b[=>]")
_SECTOR_SIZE_RE = re.compile(r"sector size=(\d+)")
_PART_LINE_RE = re.compile(
    r"^\s*(\d+)\s+[PE*L ]\s+(.+?)\s+\d+\s+\d+\s+\d+\s+\d+\s+\d+\s+\d+\s+(\d+)(?:\s+\[(.*?)\])?\s*$"
)
_PASS_RE = re.compile(r"Pass\s+(\d+)")
_SECTOR_PROG_RE = re.compile(r"Reading sector\s+(\d+)/(\d+)")
_ETA_RE = re.compile(r"Estimated time to completion\s+(\d+)h(\d+)m(\d+)")
_FILES_RE = re.compile(r"(\d+)\s+files?\s+found")
_RANGE_RE = re.compile(r"^(\d+)-(\d+)$")

_active_recovery_jobs = set()


class RecoveryError(Exception):
    pass


@dataclass(frozen=True)
class FormatOption:
    key: str
    label: str
    category: str


# Verified against PhotoRec 7.2 `fileopt` parser.
# Note: Sony ARW / CR2 / NEF / DNG are carved under `tif`; MP4 / HEIC / CR3 under `mov`; AVI / WAV / WebP under `riff`.
FORMAT_OPTIONS: Tuple[FormatOption, ...] = (
    FormatOption("jpg", "JPEG (.jpg)", "Photos"),
    FormatOption("tif", "TIFF / RAW (.arw, .cr2, .nef, .dng, .tif)", "Photos"),
    FormatOption("png", "PNG (.png)", "Photos"),
    FormatOption("raf", "Fujifilm RAW (.raf)", "Photos"),
    FormatOption("orf", "Olympus RAW (.orf)", "Photos"),
    FormatOption("rw2", "Panasonic RAW (.rw2)", "Photos"),
    FormatOption("psd", "Photoshop (.psd)", "Photos"),
    FormatOption("gif", "GIF (.gif)", "Photos"),
    FormatOption("bmp", "Bitmap (.bmp)", "Photos"),
    FormatOption("mov", "MP4 / MOV / HEIC / CR3 (.mp4, .mov, .heic, .cr3)", "Video & Audio"),
    FormatOption("riff", "AVI / WAV / WebP (.avi, .wav, .webp)", "Video & Audio"),
    FormatOption("mkv", "Matroska Video (.mkv)", "Video & Audio"),
    FormatOption("mpg", "MPEG Video (.mpg)", "Video & Audio"),
    FormatOption("m2ts", "AVCHD / Blu-ray (.m2ts)", "Video & Audio"),
    FormatOption("mp3", "MP3 Audio (.mp3)", "Video & Audio"),
    FormatOption("flac", "FLAC Audio (.flac)", "Video & Audio"),
    FormatOption("pdf", "PDF Document (.pdf)", "Documents & Archives"),
    FormatOption("doc", "Microsoft Office (.doc, .xls, .ppt)", "Documents & Archives"),
    FormatOption("zip", "ZIP & Modern Office (.zip, .docx, .xlsx, .pptx)", "Documents & Archives"),
    FormatOption("txt", "Plain Text / UTF-8 (.txt)", "Documents & Archives"),
    FormatOption("rar", "RAR Archive (.rar)", "Documents & Archives"),
    FormatOption("7z", "7-Zip Archive (.7z)", "Documents & Archives"),
    FormatOption("sqlite", "SQLite Database (.sqlite)", "Documents & Archives"),
)

PRESETS: Dict[str, Tuple[str, Optional[FrozenSet[str]], str]] = {
    "photos": (
        "Photos (JPG + RAW / ARW)",
        frozenset({"jpg", "tif", "png", "raf", "orf", "rw2"}),
        "JPEG, Sony ARW, Canon CR2, Nikon NEF, DNG, PNG, Fuji/Olympus/Panasonic RAW",
    ),
    "photos_video": (
        "Photos + Video",
        frozenset({"jpg", "tif", "png", "raf", "orf", "rw2", "mov", "riff", "mkv", "mpg", "m2ts"}),
        "All photo formats plus MP4, MOV, HEIC, CR3, AVI, MKV, MPEG, AVCHD",
    ),
    "documents": (
        "Documents",
        frozenset({"pdf", "doc", "zip", "txt", "rar", "7z", "sqlite"}),
        "PDF, Word/Excel/PowerPoint, ZIP, RAR, 7-Zip, text, SQLite",
    ),
    "all": (
        "All file types",
        None,
        "Every file signature supported by PhotoRec",
    ),
}


@dataclass(frozen=True)
class Partition:
    number: Optional[int]
    label: str
    sectors: int
    sector_size: int = 512
    is_whole: bool = False

    @property
    def size_bytes(self) -> int:
        return self.sectors * self.sector_size


@dataclass(frozen=True)
class RecoveryConfig:
    image_path: str
    output_root: str
    formats: Optional[FrozenSet[str]] = None
    partition: Optional[int] = None
    paranoid: bool = True
    keep_corrupted: bool = False
    resume_job_dir: Optional[str] = None


@dataclass(frozen=True)
class ResumableSession:
    job_dir: str
    image_path: str
    remaining_sectors: int
    total_sectors: int
    recovered_files: int
    timestamp: str


def check_recovery_destination(image_path: str, output_root: str) -> str:
    """Validate source image and destination directory. Returns a free-space summary or raises RecoveryError."""
    if not image_path:
        raise RecoveryError("Selected disk image does not exist.")
    if image_path.startswith("\\\\.\\") or os.path.realpath(image_path).startswith("/dev/"):
        raise RecoveryError("RecoverX only scans disk images, never live devices.")
    if not os.path.isfile(image_path):
        raise RecoveryError("Selected disk image does not exist.")
    if not output_root:
        raise RecoveryError("Choose a recovery destination folder.")
    if output_root.startswith("\\\\.\\") or os.path.realpath(output_root).startswith("/dev"):
        raise RecoveryError("Destination cannot be a device path.")

    probe = os.path.abspath(output_root)
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    if not os.path.isdir(probe) or not os.access(probe, os.W_OK):
        raise RecoveryError("Destination folder is not writable.")

    free = shutil.disk_usage(probe).free
    if free < 10 * 1024 * 1024:
        raise RecoveryError(f"Not enough free space in destination ({human_size(free)} free).")
    return f"{human_size(free)} free"


def build_photorec_command(config: RecoveryConfig) -> str:
    """Build a PhotoRec 7.2 `/cmd` argument string from a RecoveryConfig."""
    parts: List[str] = []
    if config.partition is None:
        parts.append("partition_none")

    if config.formats is None:
        parts.extend(["fileopt", "everything", "enable"])
    else:
        if not config.formats:
            raise ValueError("Select at least one file type.")
        parts.extend(["fileopt", "everything", "disable"])
        for key in sorted(config.formats):
            parts.extend([key, "enable"])

    parts.extend([
        "options",
        "paranoid" if config.paranoid else "paranoid_no",
        "keep_corrupted_file" if config.keep_corrupted else "keep_corrupted_file_no",
    ])
    if config.partition is not None:
        parts.extend([str(config.partition), "wholespace"])
    parts.append("search")
    return ",".join(parts)


def inspect_image_partitions(image_path: str, photorec_path: Optional[str] = None) -> List[Partition]:
    """Probe partition layout of a disk image using PhotoRec. Always returns Whole image first."""
    try:
        img_size = os.path.getsize(image_path)
    except OSError:
        img_size = 0
    sector_size = 512
    whole = Partition(
        number=None,
        label=f"Whole image — recommended ({human_size(img_size)})",
        sectors=img_size // sector_size if img_size else 0,
        sector_size=sector_size,
        is_whole=True,
    )
    binary = photorec_path or find_tool("photorec")
    if not binary or not os.path.isfile(image_path):
        return [whole]

    found: List[Partition] = []
    try:
        with tempfile.TemporaryDirectory(prefix="rx-part-") as tmpdir:
            subprocess.run(
                [binary, "/log", "/cmd", image_path, ""],
                cwd=tmpdir,
                capture_output=True,
                text=True,
                timeout=15,
            )
            log_path = os.path.join(tmpdir, "photorec.log")
            if not os.path.isfile(log_path):
                return [whole]
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        for line in lines:
            sm = _SECTOR_SIZE_RE.search(line)
            if sm:
                sector_size = int(sm.group(1)) or 512
                continue
            pm = _PART_LINE_RE.match(line)
            if pm:
                num = int(pm.group(1))
                fs_type = pm.group(2).strip()
                sectors = int(pm.group(3))
                name = (pm.group(4) or "").strip()
                desc = f"Partition {num} · {fs_type}"
                if name:
                    desc += f" [{name}]"
                desc += f" ({human_size(sectors * sector_size)})"
                found.append(Partition(number=num, label=desc, sectors=sectors, sector_size=sector_size))
    except Exception:  # noqa: BLE001
        return [whole]

    whole = Partition(
        number=None,
        label=f"Whole image — recommended ({human_size(img_size)})",
        sectors=img_size // sector_size if img_size else 0,
        sector_size=sector_size,
        is_whole=True,
    )
    return [whole] + found


def parse_session_file(ses_path: str) -> Optional[dict]:
    """Parse a PhotoRec `photorec.ses` file. Returns None if malformed or empty."""
    try:
        with open(ses_path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read().replace("\x00", "")
    except OSError:
        return None
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 3 or " " not in lines[1]:
        return None
    ts_raw = lines[0].lstrip("#").strip()
    img_part, cmd_part = lines[1].rsplit(" ", 1)
    remaining = 0
    for ln in lines[2:]:
        m = _RANGE_RE.match(ln)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            if end >= start:
                remaining += end - start + 1
    try:
        ts = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        ts = ts_raw
    return {
        "timestamp": ts,
        "image_path": img_part,
        "cmd": cmd_part,
        "remaining_sectors": remaining,
    }


def _prepare_session_for_resume(ses_path: str, image_path: Optional[str] = None) -> None:
    """Strip null padding and `,inter` marker so PhotoRec accepts the resumed session."""
    with open(ses_path, encoding="utf-8", errors="replace") as fh:
        raw = fh.read().replace("\x00", "")
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) >= 2:
        line1 = lines[1][:-6] if lines[1].endswith(",inter") else lines[1]
        if image_path and " " in line1:
            _old_img, cmd_part = line1.rsplit(" ", 1)
            line1 = f"{image_path} {cmd_part}"
        lines[1] = line1
    with open(ses_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def count_recovered_files(job_dir: str) -> Tuple[int, Dict[str, int]]:
    """Count recovered files inside `recup_dir*` subdirectories, grouped by lowercase extension."""
    total = 0
    by_ext: Dict[str, int] = {}
    try:
        entries = list(os.scandir(job_dir))
    except OSError:
        return 0, {}
    for entry in entries:
        if not entry.is_dir() or not entry.name.startswith("recup_dir"):
            continue
        for root, _, files in os.walk(entry.path):
            for name in files:
                if name == "report.xml":
                    continue
                total += 1
                _, ext = os.path.splitext(name)
                key = ext.lstrip(".").lower() if ext else "other"
                by_ext[key] = by_ext.get(key, 0) + 1
    return total, by_ext


def find_resumable_sessions(output_root: str, image_path: str) -> List[ResumableSession]:
    """Return interrupted PhotoRec sessions in `output_root` matching `image_path`, newest first."""
    if not output_root or not os.path.isdir(output_root) or not image_path:
        return []
    target_real = os.path.realpath(image_path)
    try:
        fallback_total = os.path.getsize(image_path) // 512
    except OSError:
        fallback_total = 0

    sessions: List[ResumableSession] = []
    try:
        dirs = sorted(
            (e.path for e in os.scandir(output_root) if e.is_dir() and e.name.startswith("job_")),
            reverse=True,
        )
    except OSError:
        return []

    for job_dir in dirs:
        ses_path = os.path.join(job_dir, "photorec.ses")
        if not os.path.isfile(ses_path):
            continue
        parsed = parse_session_file(ses_path)
        if not parsed or os.path.realpath(parsed["image_path"]) != target_real:
            continue
        total_sectors = fallback_total
        job_meta = os.path.join(job_dir, "job.json")
        if os.path.isfile(job_meta):
            try:
                meta = json.load(open(job_meta, encoding="utf-8"))
                total_sectors = int(meta.get("sector_total") or total_sectors)
            except (OSError, ValueError, TypeError):
                pass
        recovered, _ = count_recovered_files(job_dir)
        sessions.append(
            ResumableSession(
                job_dir=job_dir,
                image_path=parsed["image_path"],
                remaining_sectors=parsed["remaining_sectors"],
                total_sectors=total_sectors,
                recovered_files=recovered,
                timestamp=parsed["timestamp"],
            )
        )
    return sessions


def _extract_progress_fields(text_tail: str) -> dict:
    out = {}
    for m in _PASS_RE.finditer(text_tail):
        out["pass_num"] = int(m.group(1))
    for m in _SECTOR_PROG_RE.finditer(text_tail):
        out["sector_done"] = int(m.group(1))
        out["sector_total"] = int(m.group(2))
    for m in _ETA_RE.finditer(text_tail):
        h, mins, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
        out["eta_seconds"] = h * 3600 + mins * 60 + s
    for m in _FILES_RE.finditer(text_tail):
        out["files_found"] = int(m.group(1))
    return out


class _OutputReader(threading.Thread):
    """Reads PhotoRec's PTY or stdout stream and extracts live pass, sector, ETA, and file counts."""

    def __init__(self, read_fd: int, write_fd: Optional[int] = None, auto_resume: bool = False):
        super().__init__(daemon=True)
        self.read_fd = read_fd
        self.write_fd = read_fd if write_fd is None else write_fd
        self.auto_resume = auto_resume
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._sent_resume = False
        self.pass_num = 0
        self.sector_done = 0
        self.sector_total = 0
        self.eta_seconds: Optional[int] = None
        self.files_found = 0

    def stop(self):
        self._stop_event.set()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "pass_num": self.pass_num,
                "sector_done": self.sector_done,
                "sector_total": self.sector_total,
                "eta_seconds": self.eta_seconds,
                "files_found": self.files_found,
            }

    def run(self):
        raw_tail = b""
        text_tail = ""
        while not self._stop_event.is_set():
            if not is_windows():
                try:
                    r, _, _ = select.select([self.read_fd], [], [], 0.15)
                except (OSError, ValueError):
                    break
                if not r:
                    continue
            try:
                chunk = os.read(self.read_fd, 16384)
            except OSError:
                break
            if not chunk:
                break

            if self.auto_resume and not self._sent_resume and self.write_fd is not None:
                raw_tail = (raw_tail + chunk)[-4096:]
                if b"Continue previous session" in raw_tail:
                    try:
                        os.write(self.write_fd, b"y\n" if is_windows() else b"y")
                        self._sent_resume = True
                    except OSError:
                        pass
            elif b"No hard disk found" in chunk and self.write_fd is not None:
                try:
                    os.write(self.write_fd, b"\r\n" if is_windows() else b"\r")
                except OSError:
                    pass

            cleaned = _ANSI_RE.sub("\n", chunk.decode("utf-8", "replace")).replace("\r", "\n")
            text_tail = (text_tail + cleaned)[-8192:]
            fields = _extract_progress_fields(text_tail)
            if fields:
                with self._lock:
                    for k, v in fields.items():
                        setattr(self, k, v)


class _FileCounter(threading.Thread):
    """Periodically counts recovered files off the Qt UI thread so large scans stay responsive."""

    def __init__(self, job_dir: str, interval: float = 1.2):
        super().__init__(daemon=True)
        self.job_dir = job_dir
        self.interval = interval
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._counts: Tuple[int, Dict[str, int]] = (0, {})

    def stop(self):
        self._stop_event.set()

    def snapshot(self) -> Tuple[int, Dict[str, int]]:
        with self._lock:
            total, by_ext = self._counts
            return total, dict(by_ext)

    def run(self):
        while not self._stop_event.is_set():
            counts = count_recovered_files(self.job_dir)
            with self._lock:
                self._counts = counts
            if self._stop_event.wait(self.interval):
                break


class PhotoRecJob(QObject):
    """Runs PhotoRec and streams live progress/results to the UI."""

    progress = Signal(dict)
    finished = Signal(dict)

    def __init__(self, config: RecoveryConfig, parent=None):
        super().__init__(parent)
        self.config = config
        self.proc: Optional[subprocess.Popen] = None
        self.master_fd: Optional[int] = None
        self.reader: Optional[_OutputReader] = None
        self.counter: Optional[_FileCounter] = None
        self.job_dir: Optional[str] = None
        self._link_dir: Optional[str] = None
        self.cancel_requested = False
        self._started_mono = 0.0
        self._started_iso = ""
        self._fallback_total_sectors = 0
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._poll)

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _allocate_job_dir(self) -> str:
        if self.config.resume_job_dir:
            return self.config.resume_job_dir
        os.makedirs(self.config.output_root, exist_ok=True)
        base = f"job_{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        candidate = os.path.join(self.config.output_root, base)
        idx = 2
        while os.path.exists(candidate):
            candidate = os.path.join(self.config.output_root, f"{base}_{idx}")
            idx += 1
        os.makedirs(candidate, exist_ok=True)
        return candidate

    def _write_job_meta(self, extra: dict):
        if not self.job_dir:
            return
        meta_path = os.path.join(self.job_dir, "job.json")
        data = {}
        if os.path.isfile(meta_path):
            try:
                data = json.load(open(meta_path, encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        data.update(extra)
        try:
            with open(meta_path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
        except OSError:
            pass

    def start(self):
        photorec_path = find_tool("photorec")
        if not photorec_path:
            hint = "Install it with: brew install testdisk" if is_macos() else "Download TestDisk/PhotoRec from cgsecurity.org."
            raise RecoveryError(f"PhotoRec not found. {hint}")
        check_recovery_destination(self.config.image_path, self.config.output_root)

        resuming = bool(self.config.resume_job_dir)
        self.job_dir = self._allocate_job_dir()
        recup_base = os.path.join(self.job_dir, "recup_dir")
        try:
            self._fallback_total_sectors = os.path.getsize(self.config.image_path) // 512
        except OSError:
            self._fallback_total_sectors = 0

        scan_image = self.config.image_path
        if resuming and " " in scan_image and not is_windows():
            # PhotoRec's photorec.ses parser splits line 1 on spaces; use a space-free symlink.
            self._link_dir = tempfile.mkdtemp(prefix="rx-src-", dir="/tmp")
            link_path = os.path.join(self._link_dir, "image.img")
            os.symlink(os.path.realpath(scan_image), link_path)
            scan_image = link_path

        prefix = ["/usr/bin/caffeinate", "-i"] if is_macos() else []
        if resuming:
            ses_path = os.path.join(self.job_dir, "photorec.ses")
            if not os.path.isfile(ses_path):
                raise RecoveryError("Session file photorec.ses is missing; cannot resume.")
            _prepare_session_for_resume(ses_path, scan_image)
            cmd = prefix + [photorec_path, "/log", "/d", recup_base, scan_image]
        else:
            pr_cmd = build_photorec_command(self.config)
            cmd = prefix + [photorec_path, "/log", "/d", recup_base, "/cmd", scan_image, pr_cmd]

        self._started_mono = time.monotonic()
        self._started_iso = datetime.now(timezone.utc).isoformat()
        self._write_job_meta({
            "tool": "RecoverX PhotoRec runner",
            "image_path": self.config.image_path,
            "job_dir": self.job_dir,
            "formats": sorted(self.config.formats) if self.config.formats is not None else None,
            "partition": self.config.partition,
            "paranoid": self.config.paranoid,
            "keep_corrupted": self.config.keep_corrupted,
            "sector_total": self._fallback_total_sectors,
            "started": self._started_iso,
            "state": "running",
        })

        if pty is not None and not is_windows():
            master, slave = pty.openpty()
            try:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
            except OSError:
                pass
            env = {**os.environ, "TERM": "xterm-256color"}
            try:
                self.proc = subprocess.Popen(
                    cmd,
                    cwd=self.job_dir,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    close_fds=True,
                    start_new_session=True,
                    env=env,
                )
            finally:
                os.close(slave)
            self.master_fd = master
            self.reader = _OutputReader(master, master, auto_resume=resuming)
        else:
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.proc = subprocess.Popen(
                cmd,
                cwd=self.job_dir,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                close_fds=True,
                creationflags=flags,
            )
            if resuming and self.proc.stdin is not None:
                try:
                    self.proc.stdin.write(b"y\n")
                    self.proc.stdin.flush()
                except OSError:
                    pass
            write_fd = self.proc.stdin.fileno() if self.proc.stdin is not None else None
            self.reader = _OutputReader(self.proc.stdout.fileno(), write_fd, auto_resume=resuming)

        self.reader.start()
        self.counter = _FileCounter(self.job_dir)
        self.counter.start()
        _active_recovery_jobs.add(self)
        self.progress.emit({
            "state": "scanning",
            "job_dir": self.job_dir,
            "pass_num": 0,
            "sector_done": 0,
            "sector_total": self._fallback_total_sectors,
            "fraction": 0.0,
            "elapsed": 0.0,
            "eta": None,
            "total_files": 0,
            "by_ext": {},
        })
        self.timer.start()

    def cancel(self):
        self.cancel_requested = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                if is_windows():
                    ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
                    if ctrl_break is not None:
                        proc.send_signal(ctrl_break)
                        QTimer.singleShot(3000, lambda p=proc: self._force_terminate_windows(p))
                    else:
                        proc.terminate()
                else:
                    os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, OSError):
                pass

    @staticmethod
    def _force_terminate_windows(proc: subprocess.Popen):
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _current_counts(self, force: bool = False) -> Tuple[int, Dict[str, int]]:
        if force:
            return count_recovered_files(self.job_dir or "")
        if self.counter is not None:
            return self.counter.snapshot()
        return (0, {})

    def _read_log_error(self) -> Optional[str]:
        if not self.job_dir:
            return None
        log_path = os.path.join(self.job_dir, "photorec.log")
        if not os.path.isfile(log_path):
            return None
        try:
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    s = line.strip()
                    if s.startswith("Syntax error") or s.startswith("No disk found"):
                        return s
        except OSError:
            pass
        return None

    def _poll(self):
        snap = self.reader.snapshot() if self.reader else {}
        elapsed = time.monotonic() - self._started_mono
        sector_done = snap.get("sector_done", 0)
        sector_total = snap.get("sector_total", 0) or self._fallback_total_sectors

        if sector_done == 0 and self.job_dir:
            parsed = parse_session_file(os.path.join(self.job_dir, "photorec.ses"))
            if parsed and sector_total > 0 and parsed["remaining_sectors"] <= sector_total:
                sector_done = sector_total - parsed["remaining_sectors"]

        fraction = min(1.0, max(0.0, sector_done / sector_total)) if sector_total > 0 else 0.0
        exited = self.proc is not None and self.proc.poll() is not None

        if not exited:
            total_files, by_ext = self._current_counts(force=False)
            self.progress.emit({
                "state": "cancelling" if self.cancel_requested else "scanning",
                "job_dir": self.job_dir,
                "pass_num": snap.get("pass_num", 0),
                "sector_done": sector_done,
                "sector_total": sector_total,
                "fraction": fraction,
                "elapsed": elapsed,
                "eta": snap.get("eta_seconds"),
                "total_files": max(total_files, snap.get("files_found", 0)),
                "by_ext": by_ext,
            })
            return

        self.timer.stop()
        if self.counter:
            self.counter.stop()
        if self.reader:
            self.reader.stop()
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        if self.reader:
            self.reader.join(timeout=2)
        if self.counter:
            self.counter.join(timeout=2)
        total_files, by_ext = self._current_counts(force=True)
        if self._link_dir:
            shutil.rmtree(self._link_dir, ignore_errors=True)
            self._link_dir = None

        rc = self.proc.returncode
        log_error = self._read_log_error()
        if self.cancel_requested:
            state = "cancelled"
            error = None
        elif log_error:
            state = "failed"
            error = log_error
        elif rc == 0:
            state = "completed"
            error = None
        else:
            state = "failed"
            error = f"PhotoRec exited with status {rc}."

        resumable = bool(self.job_dir and os.path.isfile(os.path.join(self.job_dir, "photorec.ses")))
        self._write_job_meta({
            "state": state,
            "error": error,
            "total_files": total_files,
            "by_ext": by_ext,
            "resumable": resumable,
            "sector_total": sector_total,
            "finished": datetime.now(timezone.utc).isoformat(),
        })
        _active_recovery_jobs.discard(self)
        self.finished.emit({
            "state": state,
            "error": error,
            "job_dir": self.job_dir,
            "total_files": total_files,
            "by_ext": by_ext,
            "resumable": resumable,
            "pass_num": snap.get("pass_num", 0),
            "sector_done": sector_total if state == "completed" else sector_done,
            "sector_total": sector_total,
            "elapsed": elapsed,
        })


def cancel_all_recovery_jobs():
    """Terminate any running PhotoRec subprocess groups when the app quits."""
    for job in list(_active_recovery_jobs):
        job.cancel()
