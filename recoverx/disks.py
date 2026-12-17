"""External disk discovery and volume helpers (delegated to active OS platform backend)."""

from .platform import (  # noqa: F401
    Disk,
    get_disk,
    list_external_disks,
    mount_disk,
    unmount_disk,
    volume_info_for_path,
)
