"""External disk discovery and volume helpers built on `diskutil`."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import List, Optional

from .utils import run_plist

_WHOLE_DISK_RE = re.compile(r"(disk\d+)")


@dataclass(frozen=True)
class Disk:
    id: str
    name: str
    size: int
    protocol: str
    readonly: bool
    block_size: int

    @property
    def device(self) -> str:
        return f"/dev/{self.id}"

    @property
    def raw(self) -> str:
        return f"/dev/r{self.id}"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "protocol": self.protocol,
            "readonly": self.readonly,
            "block_size": self.block_size,
            "device": self.device,
            "raw": self.raw,
        }


def _disk_from_info(identifier: str, info: dict) -> Optional[Disk]:
    # Skip virtual/synthesized containers, disk images, and OS-internal media.
    if (
        info.get("VirtualOrPhysical") == "Virtual"
        or info.get("BusProtocol") == "Disk Image"
        or info.get("OSInternalMedia", False)
        or "APFSContainerReference" in info
    ):
        return None
    if not info.get("WholeDisk", True) or info.get("PartitionMapPartition", False):
        return None
    # Accept external drives and built-in removable readers (e.g. PCIe SDXC), while excluding internal SSDs.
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
    """Re-query a disk right now. Returns None if it is gone or no longer external."""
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
    """Describe the volume holding `path`: filesystem and the physical whole disks backing it."""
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
    """Unmount all volumes on the disk. This does not write to the media."""
    _diskutil("unmountDisk", identifier)


def mount_disk(identifier: str) -> None:
    _diskutil("mountDisk", identifier)
