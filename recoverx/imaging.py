"""GUI-side imaging orchestration: destination checks and the privileged helper job."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from .disks import Disk, volume_info_for_path
from .utils import human_size

HELPER = Path(__file__).resolve().with_name("imaging_helper.py")
FAT32_LIMIT = 4 * 1024 ** 3 - 1
FREE_SPACE_MARGIN = 256 * 1024 ** 2
IMAGE_SUFFIXES = (".img", ".dd")

_active_jobs = set()


class DestinationError(Exception):
    pass


@functools.lru_cache(maxsize=16)
def _volume_info(folder: str) -> dict:
    return volume_info_for_path(folder)


def clear_volume_cache():
    _volume_info.cache_clear()


def default_image_name(disk: Disk) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", disk.name).strip("-") or "disk"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{safe}_{disk.id}_{stamp}.img"


def check_destination(disk: Disk, folder: str, filename: str) -> str:
    """Validate the destination. Returns a human summary or raises DestinationError."""
    if not folder or not os.path.isdir(folder):
        raise DestinationError("Choose an existing destination folder.")
    if os.path.realpath(folder).startswith("/dev"):
        raise DestinationError("Destination cannot be a device path.")
    if not os.access(folder, os.W_OK):
        raise DestinationError("Destination folder is not writable.")
    if not filename or "/" in filename or filename.startswith("."):
        raise DestinationError("Enter a valid image file name.")
    if not filename.lower().endswith(IMAGE_SUFFIXES):
        raise DestinationError("File name must end in .img or .dd.")
    target = os.path.join(folder, filename)
    if os.path.lexists(target):
        raise DestinationError("A file with that name already exists.")

    try:
        vol = _volume_info(os.path.realpath(folder))
    except Exception as exc:  # noqa: BLE001
        raise DestinationError(f"Could not identify the destination volume: {exc}")
    if disk.id in vol["whole_disks"]:
        raise DestinationError("Destination is on the source disk. Choose a different drive.")
    if vol["filesystem"] == "msdos" and disk.size > FAT32_LIMIT:
        raise DestinationError("Destination is FAT32, which cannot store files larger than 4 GB.")

    free = shutil.disk_usage(folder).free
    needed = disk.size + FREE_SPACE_MARGIN
    if free < needed:
        raise DestinationError(
            f"Not enough free space: need {human_size(needed)}, have {human_size(free)}."
        )
    return f"{vol['filesystem_name']} volume · {human_size(free)} free · needs {human_size(disk.size)}"


def _helper_python() -> str:
    """Return an executable Python binary outside $HOME to avoid macOS TCC restrictions."""
    home = os.path.realpath(str(Path.home()))
    home_prefix = home + os.sep
    base_exec = getattr(sys, "_base_executable", "") or ""
    candidates = [sys.executable, base_exec, "/usr/bin/python3"]
    for raw in candidates:
        if not raw:
            continue
        resolved = os.path.realpath(raw)
        if resolved != home and not resolved.startswith(home_prefix):
            if os.path.isfile(resolved) and os.access(resolved, os.X_OK):
                return resolved
    return "/usr/bin/python3"


class _SocketWriter(threading.Thread):
    """Receives raw disk bytes over a Unix socket and writes the destination image as the user."""

    def __init__(self, sock_path: str, image_path: str):
        super().__init__(daemon=True)
        self.sock_path = sock_path
        self.image_path = image_path
        self.connected = False
        self.file_created = False
        self.bytes_written = 0
        self.sha256: Optional[str] = None
        self.write_error: Optional[str] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._conn: Optional[socket.socket] = None

        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(sock_path)
        os.chmod(sock_path, 0o600)
        self._server.listen(1)
        self._server.settimeout(0.25)

    def stop(self):
        self._stop_event.set()
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except OSError:
                    pass

    def run(self):
        dst = None
        sha = hashlib.sha256()
        try:
            conn = None
            while not self._stop_event.is_set():
                try:
                    conn, _ = self._server.accept()
                    break
                except socket.timeout:
                    continue
            if conn is None:
                return

            with self._lock:
                self._conn = conn
            self.connected = True
            conn.settimeout(0.5)

            dst = os.open(self.image_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            self.file_created = True

            while not self._stop_event.is_set():
                try:
                    chunk = conn.recv(4 * 1024 * 1024)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                view = memoryview(chunk)
                while view:
                    n = os.write(dst, view)
                    view = view[n:]
                sha.update(chunk)
                self.bytes_written += len(chunk)
        except OSError as exc:
            if not self._stop_event.is_set():
                self.write_error = str(exc)
        finally:
            if dst is not None:
                if not self._stop_event.is_set() and self.write_error is None:
                    try:
                        os.fsync(dst)
                    except OSError:
                        pass
                try:
                    os.close(dst)
                except OSError:
                    pass
            with self._lock:
                conn = self._conn
                self._conn = None
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            try:
                self._server.close()
            except OSError:
                pass
            self.sha256 = sha.hexdigest()


class ImagingJob(QObject):
    """Runs imaging_helper.py as root via sudo and writes via Unix socket."""

    progress = Signal(dict)
    finished = Signal(dict)

    def __init__(self, disk: Disk, image_path: str, parent=None):
        super().__init__(parent)
        self.disk = disk
        self.image_path = image_path
        self.proc = None
        self.writer: Optional[_SocketWriter] = None
        self.workdir = tempfile.mkdtemp(prefix="recoverx-", dir="/tmp")
        os.chmod(self.workdir, 0o755)
        self.helper_copy = os.path.join(self.workdir, "imaging_helper.py")
        shutil.copyfile(HELPER, self.helper_copy)
        os.chmod(self.helper_copy, 0o644)
        self.sock_path = os.path.join(self.workdir, "stream.sock")
        self.progress_file = os.path.join(self.workdir, "progress.json")
        self.cancel_file = os.path.join(self.workdir, "cancel")
        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self._poll)
        self.cancel_requested = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _argv(self) -> list:
        return [
            "/usr/bin/sudo", "-S", "-k", "-p", "",
            "/usr/bin/caffeinate", "-i",
            _helper_python(), "-I", self.helper_copy,
            "--source", self.disk.raw,
            "--socket", self.sock_path,
            "--size", str(self.disk.size),
            "--block-size", str(self.disk.block_size),
            "--progress", self.progress_file,
            "--cancel", self.cancel_file,
            "--meta", json.dumps(self.disk.to_dict()),
        ]

    def _command(self) -> str:
        return " ".join(shlex.quote(c) for c in self._argv())

    def start(self, password: str):
        self.writer = _SocketWriter(self.sock_path, self.image_path)
        self.writer.start()

        self.proc = subprocess.Popen(
            self._argv(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if self.proc.stdin is not None:
            try:
                self.proc.stdin.write(password + "\n")
                self.proc.stdin.flush()
            except BrokenPipeError:
                pass
            finally:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
                self.proc.stdin = None

        _active_jobs.add(self)
        self.progress.emit({"state": "authorizing"})
        self.timer.start()

    def cancel(self):
        self.cancel_requested = True
        try:
            Path(self.cancel_file).touch()
        except OSError:
            pass
        if self.writer is not None and self.writer.connected:
            self.writer.stop()

    def _read_status(self):
        try:
            with open(self.progress_file) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def _poll(self):
        status = self._read_status()
        if self.proc.poll() is None:
            if status:
                self.progress.emit(status)
            return

        self.timer.stop()
        stderr = ""
        if self.proc.stderr is not None:
            try:
                stderr = self.proc.stderr.read()
            except OSError:
                pass
            finally:
                try:
                    self.proc.stderr.close()
                except OSError:
                    pass
        if self.proc.stdout is not None:
            try:
                self.proc.stdout.close()
            except OSError:
                pass
        if self.writer is not None:
            if not self.writer.connected:
                self.writer.stop()
            self.writer.join(timeout=15)

        status = self._read_status() or status
        error_code = (status or {}).get("error_code")
        if self.writer is not None and self.writer.write_error:
            state = "failed"
            error = self.writer.write_error
        elif status is None or status.get("state") in ("starting", "imaging"):
            low_err = (stderr or "").lower()
            if "incorrect password" in low_err or "sorry, try again" in low_err:
                state = "auth_failed"
                error = "Incorrect administrator password. Please try again."
            elif self.cancel_requested:
                state = "cancelled"
                error = None
            else:
                state = "failed"
                error = (stderr or "").strip() or "Imaging helper exited unexpectedly."
        else:
            state = status["state"]
            error = status.get("error")

        if error and not error_code and "Operation not permitted" in error and self.disk.raw in error:
            error_code = "full_disk_access"

        if state == "completed" and self.writer is not None:
            helper_sha = (status or {}).get("sha256")
            if self.writer.bytes_written != self.disk.size or self.writer.sha256 != helper_sha:
                state = "failed"
                error = f"Stream integrity mismatch ({self.writer.bytes_written} vs {self.disk.size} bytes)."

        digest = self.writer.sha256 if (state == "completed" and self.writer is not None) else None
        final_image = self.image_path if (self.writer is not None and self.writer.file_created) else None

        if state == "cancelled" and final_image:
            try:
                os.remove(final_image)
            except FileNotFoundError:
                pass
            final_image = None
        elif state == "failed" and final_image:
            partial = final_image + ".partial"
            try:
                os.replace(final_image, partial)
                final_image = partial
            except OSError:
                pass

        bad_ranges = (status or {}).get("bad_ranges") or []
        bad_sectors = (status or {}).get("bad_sectors", 0)
        bytes_done = self.writer.bytes_written if self.writer is not None else (status or {}).get("bytes_done", 0)

        if final_image:
            now_iso = datetime.now(timezone.utc).isoformat()
            log = {
                "tool": "RecoverX imaging helper",
                "state": state,
                "error": error,
                "source": self.disk.raw,
                "source_info": self.disk.to_dict(),
                "image": final_image,
                "bytes_expected": self.disk.size,
                "bytes_copied": bytes_done,
                "block_size": self.disk.block_size,
                "sha256": digest,
                "unreadable_sectors": sum((e - s) // self.disk.block_size for s, e in bad_ranges),
                "unreadable_ranges": bad_ranges,
                "started": (status or {}).get("started") or now_iso,
                "finished": (status or {}).get("finished") or now_iso,
            }
            try:
                with open(final_image + ".log.json", "w") as fh:
                    json.dump(log, fh, indent=2)
                if digest:
                    with open(final_image + ".sha256", "w") as fh:
                        fh.write(f"{digest}  {os.path.basename(final_image)}\n")
            except OSError as exc:
                if state == "completed" and not error:
                    error = f"Warning: could not write sidecar files: {exc}"

        result = {
            "state": state,
            "error": error,
            "error_code": error_code,
            "sha256": digest,
            "image": final_image,
            "bytes_done": bytes_done,
            "bad_sectors": bad_sectors,
        }
        self._cleanup()
        self.finished.emit(result)

    def _cleanup(self):
        _active_jobs.discard(self)
        if self.writer is not None:
            self.writer.stop()
            if self.writer.is_alive():
                self.writer.join(timeout=5)
        shutil.rmtree(self.workdir, ignore_errors=True)


def cancel_all_jobs():
    """Called when the app quits so no root helper keeps running in the background."""
    for job in list(_active_jobs):
        job.cancel()
