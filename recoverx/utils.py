"""Small shared helpers: formatting, diskutil plist calls, AppleScript quoting."""

import plistlib
import subprocess


def human_size(n):
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(n)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1024


def human_duration(seconds):
    if seconds is None or seconds < 0:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def run_plist(args, timeout=30):
    result = subprocess.run(args, capture_output=True, check=True, timeout=timeout)
    return plistlib.loads(result.stdout)


def applescript_quote(value):
    """Return value as an AppleScript string literal (escape backslashes first, then quotes)."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped + '"'


def open_in_terminal(command):
    """Run a shell command in a new Terminal window."""
    script = "tell application \"Terminal\" to do script " + applescript_quote(command)
    subprocess.Popen(["osascript", "-e", script, "-e", "tell application \"Terminal\" to activate"])
