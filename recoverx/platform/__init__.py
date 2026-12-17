"""Cross-platform backend selector and bundled binary discovery."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import List, Optional

from .types import Disk

PLATFORM_NAME = sys.platform


def is_macos() -> bool:
    return PLATFORM_NAME == "darwin"


def is_windows() -> bool:
    return PLATFORM_NAME == "win32"


if is_windows():
    from .windows import (  # noqa: F401
        get_disk, is_windows_admin, launch_elevated, list_external_disks, mount_disk,
        open_in_terminal, open_path, open_permission_settings, render_raw_fallback, reveal_path,
        unmount_disk, volume_info_for_path,
    )
else:
    from .macos import (  # noqa: F401
        get_disk, list_external_disks, mount_disk, open_in_terminal, open_path,
        open_permission_settings, render_raw_fallback, reveal_path, unmount_disk,
        volume_info_for_path,
    )

    def is_windows_admin() -> bool:
        return False

    def launch_elevated(_executable: str, _args: List[str]) -> bool:
        return False


def default_ui_font_family() -> str:
    return "Segoe UI" if is_windows() else ".AppleSystemUIFont"


def bundled_bin_dirs() -> List[str]:
    """Return candidate directories holding bundled PhotoRec / TestDisk binaries."""
    dirs: List[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(os.path.join(meipass, "bin"))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    dirs.append(os.path.join(exe_dir, "bin"))
    dirs.append(os.path.abspath(os.path.join(exe_dir, "..", "Resources", "bin")))
    repo_root = Path(__file__).resolve().parents[2]
    dirs.append(str(repo_root / "packaging" / "bin"))
    return dirs


def find_tool(name: str) -> Optional[str]:
    """Locate `photorec` or `testdisk` from app bundle first, then standard paths / PATH."""
    if is_windows():
        names = [f"{name}_win.exe", f"{name}.exe", name]
        extra_dirs = [r"C:\Program Files\TestDisk", r"C:\testdisk"]
    else:
        names = [name]
        extra_dirs = ["/opt/homebrew/bin", "/usr/local/bin"]

    for folder in bundled_bin_dirs() + extra_dirs:
        for cand_name in names:
            full = os.path.join(folder, cand_name)
            if os.path.isfile(full) and (is_windows() or os.access(full, os.X_OK)):
                return full

    for cand_name in names:
        found = shutil.which(cand_name)
        if found:
            return found
    return None
