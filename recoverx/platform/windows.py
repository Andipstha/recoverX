"""Windows backend adapter: CIM/PowerShell disk & volume discovery, UAC, and Explorer actions."""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
from typing import List, Optional

from .types import Disk

_EXTERNAL_BUS_TYPES = frozenset({"USB", "SD", "MMC", "1394", "Thunderbolt"})
_DRIVE_NUM_RE = re.compile(r"PhysicalDrive(\d+)$", re.IGNORECASE)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_ps(script: str, timeout: int = 20) -> str:
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip() or "PowerShell query failed")
    return res.stdout.strip()


def parse_windows_disks_json(raw_json: str) -> List[Disk]:
    """Parse PowerShell `Get-Disk | ConvertTo-Json` output into external/removable `Disk` objects."""
    text = (raw_json or "").strip()
    if not text:
        return []
    data = json.loads(text)
    rows = [data] if isinstance(data, dict) else list(data)
    disks: List[Disk] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("IsBoot") or row.get("IsSystem") or row.get("IsOffline"):
            continue
        bus = str(row.get("BusType") or "").strip()
        removable = bool(row.get("Removable"))
        if bus not in _EXTERNAL_BUS_TYPES and not removable:
            continue
        num = row.get("Number")
        size = int(row.get("Size") or 0)
        if num is None or size <= 0:
            continue
        sector = int(row.get("LogicalSectorSize") or 512) or 512
        ident = f"PhysicalDrive{int(num)}"
        raw_path = rf"\\.\{ident}"
        disks.append(Disk(
            id=ident,
            name=str(row.get("FriendlyName") or "External disk").strip(),
            size=size,
            protocol=bus or "External",
            readonly=bool(row.get("IsReadOnly", False)),
            block_size=sector,
            device=raw_path,
            raw=raw_path,
        ))
    return disks


def parse_windows_volume_json(raw_json: str, drive_root: str) -> dict:
    """Parse PowerShell partition/volume JSON into RecoverX's volume info dict."""
    text = (raw_json or "").strip()
    info = json.loads(text) if text else {}
    if isinstance(info, list):
        info = info[0] if info else {}
    disk_num = info.get("DiskNumber")
    fs_raw = str(info.get("FileSystem") or "Unknown").strip()
    whole_disks = {f"PhysicalDrive{int(disk_num)}"} if disk_num is not None else set()
    return {
        "mount_point": drive_root,
        "filesystem": fs_raw.lower(),
        "filesystem_name": fs_raw or "Unknown",
        "whole_disks": whole_disks,
    }


def list_external_disks() -> List[Disk]:
    ps = (
        "$wmi = @{}; Get-CimInstance Win32_DiskDrive | ForEach-Object { $wmi[$_.Index] = $_.MediaType }; "
        "Get-Disk | Select-Object Number,FriendlyName,Size,"
        "@{N='BusType';E={$_.BusType.ToString()}},"
        "@{N='Removable';E={($wmi[$_.Number] -like '*Removable*')}},"
        "IsReadOnly,IsBoot,IsSystem,IsOffline,LogicalSectorSize"
        " | ConvertTo-Json -Compress"
    )
    return parse_windows_disks_json(_run_ps(ps))


def get_disk(identifier: str) -> Optional[Disk]:
    m = _DRIVE_NUM_RE.search(identifier or "")
    if not m:
        return None
    num = int(m.group(1))
    ps = (
        f"$wmi = (Get-CimInstance Win32_DiskDrive -Filter \"Index={num}\" | Select-Object -First 1).MediaType; "
        f"Get-Disk -Number {num} | Select-Object Number,FriendlyName,Size,"
        "@{N='BusType';E={$_.BusType.ToString()}},"
        "@{N='Removable';E={($wmi -like '*Removable*')}},"
        "IsReadOnly,IsBoot,IsSystem,IsOffline,LogicalSectorSize"
        " | ConvertTo-Json -Compress"
    )
    try:
        disks = parse_windows_disks_json(_run_ps(ps))
    except Exception:
        return None
    return disks[0] if disks else None


def volume_info_for_path(path: str) -> dict:
    abs_path = os.path.realpath(path)
    drive, _ = os.path.splitdrive(abs_path)
    letter = drive.rstrip(":\\/")
    drive_root = f"{letter}:\\" if letter else abs_path
    if not letter or len(letter) != 1 or not letter.isalpha():
        return {
            "mount_point": drive_root,
            "filesystem": "unknown",
            "filesystem_name": "Unknown",
            "whole_disks": set(),
        }
    ps = (
        f"$p = Get-Partition -DriveLetter '{letter}' -ErrorAction SilentlyContinue | Select-Object -First 1; "
        f"$v = Get-Volume -DriveLetter '{letter}' -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "[PSCustomObject]@{ DiskNumber = if ($p) { $p.DiskNumber } else { $null }; "
        "FileSystem = if ($v) { $v.FileSystem } else { '' }; "
        "FileSystemLabel = if ($v) { $v.FileSystemLabel } else { '' } } | ConvertTo-Json -Compress"
    )
    return parse_windows_volume_json(_run_ps(ps), drive_root)


def unmount_disk(_identifier: str) -> None:
    """Windows allows reading \\\\.\\PhysicalDriveN while mounted; no unmount required."""


def mount_disk(_identifier: str) -> None:
    pass


def open_path(path: str) -> None:
    if hasattr(os, "startfile"):
        os.startfile(os.path.normpath(path))


def reveal_path(path: str) -> None:
    subprocess.Popen(["explorer", f"/select,{os.path.normpath(path)}"])


def open_in_terminal(command: str) -> None:
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd.exe", "/k", command], creationflags=flags)


def open_permission_settings() -> None:
    pass


def render_raw_fallback(_src: str, _max_px: int, _out_jpg: str) -> bool:
    return False


def is_windows_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def launch_elevated(executable: str, args: List[str]) -> bool:
    """Trigger UAC elevation for `executable` with `args`. Returns True if ShellExecuteW accepted it."""
    params = subprocess.list2cmdline(args)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params, None, 0)
    return int(rc) > 32
