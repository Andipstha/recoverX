"""macOS backend adapter: diskutil disk/volume discovery, Finder/Terminal actions, and sips."""

from __future__ import annotations

import os
import re
import subprocess
from typing import List, Optional

from ..utils import applescript_quote, run_plist
from .types import Disk

_WHOLE_DISK_RE = re.compile(r"(disk\d+)")


def _disk_from_info(identifier: str, info: dict) -> Optional[Disk]:
    if (
        info.get("VirtualOrPhysical") == "Virtual"
        or info.get("BusProtocol") == "Disk Image"
        or info.get("OSInternalMedia", False)
        or "APFSContainerReference" in info
    ):
        return None
    if not info.get("WholeDisk", True) or info.get("PartitionMapPartition", False):
        return None
    is_external_or_removable = bool(
        info.get("RemovableMediaOrExternalDevice")
        or info.get("Removable")
        or info.get("RemovableMedia")
        or not info.get("Internal", False)
    )
    if not is_external_or_removable:
        return None
    return Disk(
        id=identifier,
        name=info.get("MediaName") or info.get("VolumeName") or "External disk",
        size=int(info.get("TotalSize", 0) or info.get("Size", 0)),
        protocol=info.get("Protocol") or info.get("BusProtocol") or "External",
        readonly=bool(info.get("ReadOnly", False) or not info.get("WritableMedia", True)),
        block_size=int(info.get("DeviceBlockSize", 512) or 512),
        device=f"/dev/{identifier}",
        raw=f"/dev/r{identifier}",
    )


def list_external_disks() -> List[Disk]:
    data = run_plist(["diskutil", "list", "-plist"])
    disks = []
    for identifier in data.get("WholeDisks", []):
        try:
            info = run_plist(["diskutil", "info", "-plist", f"/dev/{identifier}"])
        except Exception:
            continue
        disk = _disk_from_info(identifier, info)
        if disk and disk.size > 0:
            disks.append(disk)
    return disks


def get_disk(identifier: str) -> Optional[Disk]:
    try:
        info = run_plist(["diskutil", "info", "-plist", f"/dev/{identifier}"])
    except Exception:
        return None
    return _disk_from_info(identifier, info)


def _mount_point_for(path: str) -> str:
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def volume_info_for_path(path: str) -> dict:
    mount = _mount_point_for(path)
    info = run_plist(["diskutil", "info", "-plist", mount])
    whole_disks = set()
    for key in ("ParentWholeDisk", "DeviceIdentifier"):
        m = _WHOLE_DISK_RE.match(info.get(key, "") or "")
        if m:
            whole_disks.add(m.group(1))
    for store in info.get("APFSPhysicalStores", []) or []:
        m = _WHOLE_DISK_RE.match(store.get("APFSPhysicalStore", "") or "")
        if m:
            whole_disks.add(m.group(1))
    return {
        "mount_point": mount,
        "filesystem": (info.get("FilesystemType") or "").lower(),
        "filesystem_name": info.get("FilesystemName") or info.get("FilesystemType") or "Unknown",
        "whole_disks": whole_disks,
    }


def _diskutil(action: str, identifier: str) -> None:
    result = subprocess.run(
        ["diskutil", action, f"/dev/{identifier}"], capture_output=True, text=True, timeout=60
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip() or f"diskutil {action} failed")


def unmount_disk(identifier: str) -> None:
    _diskutil("unmountDisk", identifier)


def mount_disk(identifier: str) -> None:
    _diskutil("mountDisk", identifier)


def open_path(path: str) -> None:
    subprocess.Popen(["open", path])


def reveal_path(path: str) -> None:
    subprocess.Popen(["open", "-R", path])


def open_in_terminal(command: str) -> None:
    script = 'tell application "Terminal" to do script ' + applescript_quote(command)
    subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'])


def open_permission_settings() -> None:
    subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"])


def render_raw_fallback(src: str, max_px: int, out_jpg: str) -> bool:
    if not os.path.isfile("/usr/bin/sips"):
        return False
    res = subprocess.run(
        ["/usr/bin/sips", "-s", "format", "jpeg", "-Z", str(max_px), src, "--out", out_jpg],
        capture_output=True,
        timeout=15,
    )
    return res.returncode == 0 and os.path.isfile(out_jpg) and os.path.getsize(out_jpg) > 0
