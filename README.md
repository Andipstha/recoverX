<div align="center">

<img src="docs/assets/RecoverX.png" alt="RecoverX" width="96" />

<h1>RecoverX</h1>

<p><strong>Safe read-only disk imaging, live PhotoRec carving, and a fast JPG/RAW recovery browser for macOS &amp; Windows.</strong></p>

<p>
  <a href="https://github.com/Andipstha/recoverX/releases/latest">
    <img src="https://img.shields.io/badge/version-v1.0.0-4C8DFF?style=flat-square" alt="Version v1.0.0" />
  </a>
  <img src="https://img.shields.io/badge/platform-macOS%2012%2B%20%7C%20Windows%2010%2F11-1C2029?style=flat-square" alt="Platform macOS 12+ and Windows 10/11" />
  <img src="https://img.shields.io/badge/python-3.9%2B-1C2029?style=flat-square" alt="Python 3.9+" />
  <img src="https://img.shields.io/badge/engine-PhotoRec%207.2-15302A?style=flat-square&labelColor=161920&color=4CC38A" alt="PhotoRec 7.2" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-MIT-1C2029?style=flat-square" alt="MIT License" />
  </a>
</p>

<p>
  <a href="https://andipstha.github.io/recoverX/">Website</a> &middot;
  <a href="https://github.com/Andipstha/recoverX/releases/latest">Latest Release</a> &middot;
  <a href="#quick-start">Quick Start</a> &middot;
  <a href="#safety-guarantees">Safety Guarantees</a> &middot;
  <a href="#building-standalone-apps">Building Apps</a> &middot;
  <a href="#support">Support</a>
</p>

<br />

<img src="docs/assets/workspace.png" alt="RecoverX dark-mode main recovery workspace" width="100%" />

</div>

---

## Interface Gallery

<table>
  <tr>
    <td width="33%" align="center">
      <img src="docs/assets/imaging.png" alt="Read-only sector disk imaging progress dialog" />
      <br />
      <strong>Read-Only Disk Imaging</strong>
      <br />
      <sub>Typed disk ID check, speed/ETA, SHA-256 &amp; bad-sector log</sub>
    </td>
    <td width="33%" align="center">
      <img src="docs/assets/recovery.png" alt="Live PhotoRec recovery scan progress dialog" />
      <br />
      <strong>Live PhotoRec Carving</strong>
      <br />
      <sub>Preset filters, partition scope, live counts &amp; resume support</sub>
    </td>
    <td width="33%" align="center">
      <img src="docs/assets/browser.png" alt="Recovered JPG and Sony ARW thumbnail browser with EXIF inspector" />
      <br />
      <strong>JPG &amp; ARW Browser</strong>
      <br />
      <sub>Thumbnails, EXIF metadata, full preview &amp; safe export</sub>
    </td>
  </tr>
</table>

---

## Safety Guarantees

> [!IMPORTANT]
> **Original media is never scanned or written to directly.** PhotoRec only ever runs against a read-only `.img` / `.dd` disk image on a separate destination drive, and RecoverX never invokes TestDisk Write.

- **Cross-platform native disk detection:** Uses `diskutil` on macOS (including built-in SDXC card readers and USB storage) and CIM/PowerShell (`Get-Disk`, `Get-Partition`, `Get-Volume`) on Windows.
- **Read-only raw sector copy:** Reads `/dev/rdiskN` (macOS) or `\\.\PhysicalDriveN` (Windows) strictly read-only.
- **Typed source confirmation:** Requires typing the exact disk identifier before imaging, and re-verifies identifier, byte size, and model immediately before starting.
- **Destination guardrails:** Refuses destinations located on the source disk, blocks FAT32 volumes for images over `4 GB`, verifies available free space, and never overwrites existing files.
- **Safe macOS volume unmounting:** Unmounts the source's volumes on macOS before raw imaging (optional, enabled by default). Unmounting does not write to the card.
- **Isolated recovery runs:** Saves PhotoRec output into timestamped `job_YYYYMMDD-HHMMSS/` folders inside the destination directory.
- **Non-destructive export:** Browser export **copies** selected files (originals stay intact) and automatically renames filename collisions.

> [!NOTE]
> RecoverX is a software safety workflow, not a hardware write blocker. For critical forensic evidence, use a dedicated hardware write blocker.

---

## Recovery Workflow

```mermaid
flowchart LR
    A["1. Select Drive<br/>(diskutil / CIM)"] --> B["2. Create Image<br/>(.img + .sha256 + .log.json)"]
    B --> C["3. PhotoRec Scan<br/>(presets, live counts, resumable)"]
    C --> D["4. Browse & Export<br/>(JPG / ARW previews, EXIF, safe copy)"]
```

| Stage | Capabilities |
| --- | --- |
| **Disk Imaging** | Raw `.img` creation, bad-sector zero-filling, `.sha256` checksum, `.log.json` audit trail, cancel cleanup |
| **File Carving** | Integrated PhotoRec 7.2 orchestration, presets (**Photos (JPG + RAW / ARW)**, **Photos + Video**, **Documents**, **All**), custom signature checklist, pause/resume via `photorec.ses` |
| **Media Browser** | Virtualized grid, instant JPG &amp; Sony `.arw`/RAW previews, EXIF inspector (camera, dimensions, date taken, exposure), `&lt; 100 KB` thumbnail filter, `←`/`→`/`Space` preview window |
| **Safe Export** | Copy-only export organized as **Flat folder**, **By file type**, or **By date taken** (EXIF) |

---

## Quick Start

### Option 1: Download Standalone App

Download the latest packaged build from [**GitHub Releases**](https://github.com/Andipstha/recoverX/releases/latest).
On macOS, `RecoverX.app` / `RecoverX-1.0.0-macOS.dmg` already bundles `photorec` and `testdisk`.

### Option 2: Run from Source

**Requirements:** macOS 12+ or Windows 10/11, Python 3.9+, and TestDisk/PhotoRec (`brew install testdisk` on macOS, or TestDisk installed on `PATH` / `C:\Program Files\TestDisk` on Windows).

```bash
git clone https://github.com/Andipstha/recoverX.git
cd recoverX
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m recoverx
```

On macOS, you can also double-click `run.command` in Finder.

---

## Detailed Guide

### 1. Creating a Disk Image

1. Connect your SD card or external drive and click **↻ Refresh**.
2. Select the disk and click **Create disk image…**.
3. Choose a destination folder on a **different** drive and confirm the image filename.
4. Type the disk identifier (for example `disk4` on macOS or `PhysicalDrive1` on Windows) to confirm the source.
5. Click **Start imaging** and authorize when prompted:
   - **macOS:** Enter your administrator password (`sudo`). Raw device reads require **Full Disk Access** for Terminal, your IDE, or `RecoverX.app` (**System Settings → Privacy &amp; Security → Full Disk Access**).
   - **Windows:** Approve the UAC prompt.
6. Monitor progress (copied / total bytes, MB/s speed, ETA, unreadable sectors). Clicking **Cancel imaging** stops cleanly and removes the partial file.
7. When complete, click **Use as recovery source** to load the image into the workspace.

Each completed image produces two sidecar verification files:

| File | Contents |
| --- | --- |
| `<image>.sha256` | SHA-256 digest compatible with `shasum -a 256 -c` |
| `<image>.log.json` | Source disk details, byte counts, timestamps, and unreadable sector ranges (zero-filled) |

If imaging fails mid-run, the incomplete file is preserved as `<image>.partial` alongside its log.

### 2. Photo Recovery

1. Create or pick a disk image (`.dd`, `.img`, `.dmg`, or `.bin`).
2. Pick a destination folder on a separate drive.
3. Click **Recover files… →** (or use **Open in Terminal** / **TestDisk analysis** when needed).
4. Choose scan scope (**Whole image** is recommended for formatted or damaged cards; individual detected partitions are also available).
5. Select a preset (**Photos (JPG + RAW / ARW)**, **Photos + Video**, **Documents**, or **All file types**) or expand **Customize file formats** (Sony `.arw`, `.cr2`, `.nef`, and `.dng` carve under **TIFF / RAW**).
6. Click **Start recovery →** to track pass/sector progress, ETA, and live per-extension counts.
7. Click **Cancel scan** anytime to stop gracefully while retaining recovered files and PhotoRec's `photorec.ses` checkpoint for **Resume scan**.

### 3. Browsing & Exporting Recovered Files

1. Click **Browse recovered files… →** after a scan (or open any existing recovery / `recup_dir` directory from the main window).
2. Filter by **All**, **Photos (JPG)**, **RAW (ARW…)**, **Video**, or **Other**, search by filename, toggle **Hide small (&lt; 100 KB)** to hide carved camera thumbnails, or sort by name, size, file type, or EXIF date taken.
3. Click any file to inspect its preview and EXIF metadata (dimensions, capture date, camera, exposure), or double-click for a zoomable full-size preview (`←`/`→` to step, `Space` to select).
4. Select the files you want to keep (or click **Select all visible**), then click **Export selected →** and choose **Flat folder**, **By file type**, or **By date taken**.

---

## Building Standalone Apps

Install packaging dependencies once:

```bash
.venv/bin/pip install -r requirements-dev.txt
```

<details>
<summary><strong>macOS: Build <code>RecoverX.app</code> &amp; <code>.dmg</code> (plus Developer ID signing &amp; notarization)</strong></summary>

Ensure `testdisk` / `photorec` are installed (for example via `brew install testdisk`), then run:

```bash
./packaging/build_macos.sh
```

This produces `dist/RecoverX.app` (with `photorec` and `testdisk` bundled inside) and `dist/RecoverX-1.0.0-macOS.dmg`.

To distribute with an Apple **Developer ID Application** certificate and notarization:

```bash
xcrun notarytool store-credentials "your-notarytool-keychain-profile"

SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" \
NOTARY_PROFILE="your-notarytool-keychain-profile" \
./packaging/build_macos.sh
```

</details>

<details>
<summary><strong>Windows: Build <code>RecoverX.exe</code> (with optional Authenticode signing)</strong></summary>

Place `photorec_win.exe` and `testdisk_win.exe` (plus any DLLs from the CGSecurity archive) inside `packaging\bin\`, then run in PowerShell:

```powershell
.\packaging\build_windows.ps1
```

Set `SIGN_CERT_PFX` (and optionally `SIGN_CERT_PASS`) to sign `dist\RecoverX\RecoverX.exe` with `signtool.exe`.

</details>

<details>
<summary><strong>Project Structure</strong></summary>

```text
RecoverX/
├── docs/                        # GitHub Pages static site & showcase screenshots
├── packaging/
│   ├── launcher.py
│   ├── make_icons.py
│   ├── RecoverX.spec
│   ├── entitlements.plist
│   ├── THIRD_PARTY_LICENSES.txt
│   ├── build_macos.sh
│   ├── build_windows.ps1
│   └── assets/
├── recoverx/
│   ├── __init__.py              # version (1.0.0)
│   ├── __main__.py              # python -m recoverx
│   ├── app.py                   # QApplication bootstrap + --imaging-helper dispatch
│   ├── browser.py               # file scan, JPG/ARW thumbnails, EXIF metadata, safe export
│   ├── disks.py                 # cross-platform disk re-exports
│   ├── imaging.py               # destination checks + stream writers + privileged job
│   ├── imaging_helper.py        # privileged helper: read-only raw copy, SHA-256, bad sectors
│   ├── recovery.py              # PhotoRec orchestration, presets, progress, resume
│   ├── utils.py                 # formatting, AppleScript quoting, Terminal launch
│   ├── platform/
│   │   ├── __init__.py          # OS dispatch & bundled tool lookup
│   │   ├── types.py             # Disk dataclass
│   │   ├── macos.py             # diskutil, Finder, Terminal, sips
│   │   └── windows.py           # PowerShell CIM, Explorer, UAC helpers
│   └── ui/
│       ├── styles.py
│       ├── widgets.py
│       ├── main_window.py
│       ├── imaging_dialog.py
│       ├── recovery_dialog.py
│       ├── browser_dialog.py
│       └── preview_dialog.py
├── LICENSE
├── requirements.txt
├── requirements-dev.txt
├── run.command
└── README.md
```

</details>

---

## Roadmap

- [x] **v0.1** Dark GUI, external disk detection, image selection, recovery engine launching.
- [x] **v0.2** Built-in disk imaging with device verification, progress, SHA-256 &amp; cancellation.
- [x] **v0.3** PhotoRec job orchestration, live progress, resume &amp; file-type filtering.
- [x] **v0.4** Recovered-file browser, JPG thumbnails, ARW previews, selection &amp; export.
- [x] **v1.0** Standalone signed/notarized macOS app &amp; Windows backend adapter.

---

## Support

RecoverX is free and open source. If it helped recover your photos, consider supporting development:

<p>
  <a href="https://buymeacoffee.com/andipstha">
    <img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-andipstha-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=000000" alt="Buy Me a Coffee" />
  </a>
  <a href="https://buymemomo.com/Andipstha">
    <img src="https://img.shields.io/badge/Buy%20Me%20a%20Momo-Andipstha-4C8DFF?style=for-the-badge" alt="Buy Me a Momo" />
  </a>
</p>

---

## License &amp; Credits

RecoverX source code is licensed under the [**MIT License**](LICENSE).
Standalone distributions bundle third-party tools including **TestDisk &amp; PhotoRec** (GPL-2.0-or-later), **PySide6** (LGPL-3.0), and **Pillow** (HPND). See [`packaging/THIRD_PARTY_LICENSES.txt`](packaging/THIRD_PARTY_LICENSES.txt).

<br />

<div align="center">
  <sub>Developed by <a href="https://github.com/Andipstha"><strong>Sandip Shrestha</strong></a></sub>
</div>
