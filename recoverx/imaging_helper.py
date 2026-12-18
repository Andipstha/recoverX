#!/usr/bin/env python3
"""RecoverX privileged imaging helper.

Runs as root (launched via macOS administrator authorization) and copies a raw
disk device into an image file. Standard library only, Python 3.9+.

Safety guarantees:
  * The source is opened with O_RDONLY and is never written to.
  * The source must be a raw whole-disk node (/dev/rdiskN).
  * The destination must be a new regular file (O_EXCL), never a device node.

Communication with the GUI:
  * --progress FILE : JSON status, atomically replaced ~4x per second.
  * --cancel FILE   : if this file appears, imaging stops and the partial image is deleted.
"""

import argparse
import collections
import errno
import hashlib
import json
import os
import re
import socket
import sys
import time
from datetime import datetime, timezone

SOURCE_RE = re.compile(r"^/dev/rdisk\d+$")
WIN_SOURCE_RE = re.compile(r"^\\\\\.\\PhysicalDrive\d+$", re.IGNORECASE)
CHUNK_SIZE = 4 * 1024 * 1024
STATUS_INTERVAL = 0.25
FATAL_ERRNOS = {errno.ENXIO, errno.ENODEV, errno.ENOENT, errno.EACCES, errno.EPERM}

_WIN_DISCONNECT_ERRS = frozenset({2, 20, 21, 55, 433, 1167})


def _is_transient_lock_error(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32) or exc.errno == errno.EACCES


def _retry_fs(fn, retries: int = 12, delay: float = 0.025):
    for attempt in range(retries):
        try:
            return fn()
        except OSError as exc:
            if not _is_transient_lock_error(exc) or attempt + 1 >= retries:
                raise
            time.sleep(min(0.15, delay * (attempt + 1)))


class _WinRawDisk:
    """Win32 CreateFileW raw disk reader with full sharing mode and explicit read errors."""

    def __init__(self, path: str):
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.SetFilePointerEx.argtypes = [
            wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD,
        ]
        k32.SetFilePointerEx.restype = wintypes.BOOL
        k32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.ReadFile.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._k32 = k32
        self._path = path
        self._invalid = ctypes.c_void_p(-1).value
        self._handle = None

        generic_read = 0x80000000
        share_all = 0x00000007  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
        open_existing = 3
        flag_seq = 0x08000000  # FILE_FLAG_SEQUENTIAL_SCAN

        handle = k32.CreateFileW(path, generic_read, share_all, None, open_existing, flag_seq, None)
        if handle is None or handle == self._invalid:
            err = ctypes.get_last_error()
            if err == 5:
                raise PermissionError(
                    f"Access denied opening {path} (WinError 5). "
                    "Approve the Administrator (UAC) prompt, or run RecoverX as Administrator."
                )
            raise ctypes.WinError(err)
        self._handle = handle

    def read_at(self, pos: int, length: int) -> bytes:
        ctypes = self._ctypes
        wintypes = self._wintypes
        new_pos = ctypes.c_longlong(0)
        if not self._k32.SetFilePointerEx(self._handle, pos, ctypes.byref(new_pos), 0):
            err = ctypes.get_last_error()
            self._raise_win_err(err)

        buf = (ctypes.c_char * length)()
        read_bytes = wintypes.DWORD(0)
        if not self._k32.ReadFile(self._handle, buf, length, ctypes.byref(read_bytes), None):
            err = ctypes.get_last_error()
            self._raise_win_err(err)
        return bytes(buf[: read_bytes.value])

    def _raise_win_err(self, err: int):
        if err == 5:
            raise PermissionError(f"Access denied reading {self._path} (WinError 5).")
        if err in _WIN_DISCONNECT_ERRS:
            raise OSError(errno.ENXIO, f"Source device disconnected (WinError {err})")
        raise OSError(errno.EIO, f"Disk read error on {self._path} (WinError {err})")

    def close(self):
        if self._handle is not None and self._handle != self._invalid:
            try:
                self._k32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def is_valid_source(path, platform_name=None):
    plat = platform_name or sys.platform
    if plat == "win32":
        return bool(WIN_SOURCE_RE.match(path))
    return bool(SOURCE_RE.match(path))


class CancelledBeforeStart(Exception):
    pass


class CancelledDuringRead(Exception):
    pass


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class Status:
    def __init__(self, path):
        self.path = path
        self.data = {
            "state": "starting",
            "bytes_done": 0,
            "total": 0,
            "rate": 0.0,
            "eta": None,
            "bad_sectors": 0,
            "bad_ranges": [],
            "error": None,
            "error_code": None,
            "sha256": None,
            "image": None,
            "started": None,
            "finished": None,
        }

    def update(self, critical: bool = True, **kw):
        self.data.update(kw)
        tmp = f"{self.path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w") as fh:
                json.dump(self.data, fh)
            if sys.platform != "win32":
                os.chmod(tmp, 0o644)
            _retry_fs(lambda: os.replace(tmp, self.path), retries=20 if critical else 6)
        except OSError:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            if critical:
                raise


def write_all(fd, data):
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


def parse_args(argv):
    p = argparse.ArgumentParser(description="RecoverX imaging helper")
    p.add_argument("--source", required=True)
    p.add_argument("--dest", default=None)
    p.add_argument("--socket", default=None)
    p.add_argument("--tcp-port", type=int, default=None)
    p.add_argument("--tcp-token", default=None)
    p.add_argument("--tcp-token-file", default=None)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--block-size", type=int, default=512)
    p.add_argument("--progress", required=True)
    p.add_argument("--cancel", required=True)
    p.add_argument("--uid", type=int, default=None)
    p.add_argument("--gid", type=int, default=None)
    p.add_argument("--meta", default="{}")
    return p.parse_args(argv)


def validate(args):
    if not is_valid_source(args.source):
        expected = r"\\.\PhysicalDriveN" if sys.platform == "win32" else "/dev/rdiskN"
        raise ValueError(f"Refusing source {args.source!r}: must be {expected}")
    modes = sum(bool(x) for x in (args.dest, args.socket, args.tcp_port))
    if modes != 1:
        raise ValueError("Specify exactly one of --dest, --socket, or --tcp-port")
    if args.dest is not None:
        dest = args.dest
        if not os.path.isabs(dest):
            raise ValueError("Destination must be an absolute path")
        if os.path.realpath(dest).startswith("/dev/") or dest.startswith("\\\\.\\"):
            raise ValueError("Destination must not be a device node")
        if not os.path.isdir(os.path.dirname(dest)):
            raise ValueError("Destination folder does not exist")
        if os.path.lexists(dest):
            raise ValueError("Destination file already exists")
    elif args.socket is not None:
        if not os.path.isabs(args.socket):
            raise ValueError("Socket path must be an absolute path")
        if not os.path.exists(args.socket):
            raise ValueError("Destination socket does not exist")
    else:
        if not (1 <= args.tcp_port <= 65535):
            raise ValueError("Invalid TCP port")
        if not args.tcp_token and not args.tcp_token_file:
            raise ValueError("Missing TCP authentication token")
        if args.tcp_token_file and not os.path.isfile(args.tcp_token_file):
            raise ValueError("TCP authentication token file does not exist")
    if args.size <= 0:
        raise ValueError("Invalid source size")
    if args.block_size <= 0 or args.size % args.block_size:
        raise ValueError("Source size is not a multiple of the block size")


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    started = now_iso()
    status = Status(args.progress)
    status.update(total=args.size, image=args.dest, started=started)

    block = args.block_size
    chunk = max(block, (CHUNK_SIZE // block) * block)
    total = args.size
    bad_ranges = []  # [start_byte, end_byte)
    src = dst = sock = win_disk = None
    created = []
    offset = 0
    sha = hashlib.sha256()
    state = "failed"
    error = None
    error_code = None

    def record_bad(start, length):
        if bad_ranges and bad_ranges[-1][1] == start:
            bad_ranges[-1][1] = start + length
        else:
            bad_ranges.append([start, start + length])

    def read_at(pos, length):
        if win_disk is not None:
            return win_disk.read_at(pos, length)
        os.lseek(src, pos, os.SEEK_SET)
        return os.read(src, length)

    def read_slow(pos, length, bad_so_far=0):
        """Re-read a failed chunk block by block, zero-filling unreadable blocks."""
        out = bytearray()
        bad = 0
        last_tick = time.monotonic()
        for idx, p in enumerate(range(pos, pos + length, block)):
            if idx % 16 == 0 and os.path.exists(args.cancel):
                raise CancelledDuringRead()
            try:
                data = read_at(p, block)
            except OSError as exc:
                if isinstance(exc, PermissionError) or exc.errno in FATAL_ERRNOS:
                    raise
                data = b""
                if os.path.exists(args.cancel):
                    raise CancelledDuringRead()
            if len(data) != block:
                if not data and not args.source.startswith("\\\\.\\") and not os.path.exists(args.source):
                    raise OSError(errno.ENXIO, "Source device disconnected")
                data = b"\0" * block
                record_bad(p, block)
                bad += 1
            out += data
            t_now = time.monotonic()
            if t_now - last_tick >= STATUS_INTERVAL:
                last_tick = t_now
                status.update(critical=False, bytes_done=p + block, bad_sectors=bad_so_far + bad)
        return bytes(out), bad

    try:
        validate(args)
        if os.path.exists(args.cancel):
            raise CancelledBeforeStart()

        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
            except Exception:
                pass

        o_bin = getattr(os, "O_BINARY", 0)
        if sys.platform == "win32" and args.source.startswith("\\\\.\\"):
            win_disk = _WinRawDisk(args.source)
        else:
            try:
                src = os.open(args.source, os.O_RDONLY | o_bin)
            except OSError as exc:
                if exc.errno == errno.EPERM and sys.platform == "darwin":
                    error_code = "full_disk_access"
                    raise PermissionError(
                        f"Permission denied opening {args.source}: macOS Full Disk Access is required."
                    ) from exc
                raise
        if args.socket:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2 * 1024 * 1024)
            except OSError:
                pass
            sock.connect(args.socket)
        elif args.tcp_port:
            token = args.tcp_token
            if not token and args.tcp_token_file:
                with open(args.tcp_token_file, "r", encoding="ascii") as tfh:
                    token = tfh.read().strip()
                try:
                    os.remove(args.tcp_token_file)
                except OSError:
                    pass
            if not token:
                raise ValueError("Missing TCP authentication token")
            sock = socket.create_connection(("127.0.0.1", args.tcp_port), timeout=15)
            sock.settimeout(None)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2 * 1024 * 1024)
            except OSError:
                pass
            sock.sendall((token + "\n").encode("ascii"))
        else:
            dst = os.open(args.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | o_bin, 0o644)
            created.append(args.dest)
        status.update(state="imaging")

        samples = collections.deque(maxlen=40)
        samples.append((time.monotonic(), 0))
        last_status = 0.0
        bad_sectors = 0

        while offset < total:
            if os.path.exists(args.cancel):
                state = "cancelled"
                break
            want = min(chunk, total - offset)
            try:
                data = read_at(offset, want)
                if len(data) != want:
                    raise OSError(errno.EIO, "short read")
            except OSError as exc:
                if isinstance(exc, PermissionError) or exc.errno in FATAL_ERRNOS:
                    raise
                data, bad = read_slow(offset, want, bad_sectors)
                bad_sectors += bad
            if sock is not None:
                try:
                    sock.sendall(data)
                except (BrokenPipeError, ConnectionResetError):
                    if os.path.exists(args.cancel):
                        state = "cancelled"
                        break
                    raise OSError(errno.EPIPE, "Destination writer closed connection")
            else:
                write_all(dst, data)
            sha.update(data)
            offset += len(data)

            t = time.monotonic()
            if t - last_status >= STATUS_INTERVAL:
                last_status = t
                samples.append((t, offset))
                t0, b0 = samples[0]
                rate = (offset - b0) / (t - t0) if t > t0 else 0.0
                eta = (total - offset) / rate if rate > 0 else None
                status.update(critical=False, bytes_done=offset, rate=rate, eta=eta, bad_sectors=bad_sectors)
        else:
            state = "completed"

        if dst is not None:
            os.fsync(dst)
        status.update(critical=False, bytes_done=offset, bad_sectors=bad_sectors)
    except (CancelledBeforeStart, CancelledDuringRead):
        state = "cancelled"
    except Exception as exc:  # noqa: BLE001 - report everything to the GUI
        state = "failed"
        error = str(exc)
    finally:
        if win_disk is not None:
            win_disk.close()
        for fd in (src, dst):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            except Exception:
                pass

    digest = sha.hexdigest() if state == "completed" else None
    final_image = args.dest if (args.dest and args.dest in created) else None

    if state == "cancelled" and final_image:
        _retry_fs(lambda: os.remove(final_image), retries=6, delay=0.04)
        final_image = None
    elif state == "failed" and final_image:
        partial = final_image + ".partial"
        _retry_fs(lambda: os.replace(final_image, partial), retries=6, delay=0.04)
        final_image = partial

    if final_image:
        try:
            meta = json.loads(args.meta)
        except ValueError:
            meta = {}
        log = {
            "tool": "RecoverX imaging helper",
            "state": state,
            "error": error,
            "source": args.source,
            "source_info": meta,
            "image": final_image,
            "bytes_expected": total,
            "bytes_copied": offset,
            "block_size": block,
            "sha256": digest,
            "unreadable_sectors": sum((e - s) // block for s, e in bad_ranges),
            "unreadable_ranges": bad_ranges,
            "started": started,
            "finished": now_iso(),
        }
        side_files = [final_image]
        log_path = final_image + ".log.json"
        with open(log_path, "w") as fh:
            json.dump(log, fh, indent=2)
        side_files.append(log_path)
        if digest:
            sha_path = final_image + ".sha256"
            with open(sha_path, "w") as fh:
                fh.write(f"{digest}  {os.path.basename(final_image)}\n")
            side_files.append(sha_path)
        if sys.platform != "win32" and args.uid is not None and args.gid is not None:
            for path in side_files:
                try:
                    os.chown(path, args.uid, args.gid)
                except OSError:
                    pass

    finished = now_iso()
    total_bad = sum((e - s) // block for s, e in bad_ranges)
    status.update(
        state=state,
        error=error,
        error_code=error_code,
        sha256=digest,
        image=final_image,
        bytes_done=offset,
        eta=0,
        bad_sectors=total_bad,
        bad_ranges=bad_ranges,
        started=started,
        finished=finished,
    )
    return 0 if state in ("completed", "cancelled") else 1


if __name__ == "__main__":
    sys.exit(main())
