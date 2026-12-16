# RecoverX — macOS MVP

A dark-mode desktop GUI for identifying external disks (and built-in SD card readers), creating a safe sector-by-sector **disk image**, running PhotoRec recovery with live progress and file-type filtering, and browsing/exporting recovered photos and RAW files.

## Safety scope (v0.4)

- Detects external physical disks and removable card readers using `diskutil`.
- Creates a raw disk image (`.img` / `.dd`) from `/dev/rdiskN`, opening the source **read-only**.
- Requires you to type the disk identifier to confirm the source, and re-verifies the disk (identifier, size, model) right before imaging starts.
- Refuses destinations on the source disk, FAT32 destinations for images over 4 GB, and destinations without enough free space. Never overwrites an existing file.
- May unmount the source's volumes before imaging (optional, on by default). Unmounting does not write to the media.
- PhotoRec only ever runs against a **disk image**—never a live source disk—and saves files into timestamped job folders (`job_YYYYMMDD-HHMMSS/`) at the chosen destination.
- Export in the recovered-file browser **copies** chosen files non-destructively (originals are never moved or deleted) and auto-renames collisions.
- Never runs TestDisk Write.

This is an early MVP, not a forensic-grade write blocker. macOS may mount an inserted SD card automatically. For important evidence, use a hardware write blocker.

## Requirements

- macOS 12 or newer recommended
- Python 3.9+
- Homebrew
- PhotoRec/TestDisk (`brew install testdisk`)

## Run from source

```bash
cd RecoverX
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m recoverx
```

Or double-click `run.command`.

## Creating a disk image

1. Connect the SD card / drive and click **↻ Refresh**.
2. Select the disk and click **Create disk image…**.
3. Choose a destination folder on a **different** drive and confirm the file name.
4. Type the disk identifier (e.g. `disk4`) to confirm the source.
5. Click **Start imaging** and enter your macOS administrator password when prompted. Raw disk reads require administrator privileges and **Full Disk Access** for the terminal or IDE app running RecoverX (**System Settings → Privacy & Security → Full Disk Access**).
6. Watch progress (copied / total, speed, time remaining, unreadable sectors). **Cancel imaging** stops and deletes the partial image.
7. When finished, click **Use as recovery source** to load the image for recovery.

Each completed image gets two sidecar files:

| File | Contents |
| --- | --- |
| `<image>.sha256` | SHA-256 of the image (`shasum -a 256 -c` compatible) |
| `<image>.log.json` | Source disk details, byte counts, timestamps, unreadable sector ranges |

Unreadable sectors are zero-filled and listed in the log. If imaging fails part-way, the partial file is kept as `<image>.partial` with its log. The Mac is kept awake (`caffeinate`) while imaging.

## Photo recovery (v0.3)

1. Create or choose a disk image (`.dd`, `.img`, `.dmg`, or `.bin`).
2. Choose a destination folder on a different drive.
3. Click **Recover files… →** (or use **Open in Terminal** / **TestDisk analysis** as needed).
4. Choose scan scope (**Whole image** is recommended for formatted or damaged cards; individual detected partitions are also selectable).
5. Pick a preset (**Photos (JPG + RAW / ARW)**, **Photos + Video**, **Documents**, or **All file types**) or expand **Customize file formats** to select specific signatures (Sony `.arw`, `.cr2`, `.nef`, and `.dng` are carved under **TIFF / RAW**).
6. Click **Start recovery →** and watch live pass/sector progress, ETA, and per-extension file counts.
7. Click **Cancel scan** anytime to stop gracefully while keeping files recovered so far plus PhotoRec's `photorec.ses` checkpoint so you can **Resume scan** later.

## Browsing & exporting recovered files (v0.4)

1. After a scan finishes, click **Browse recovered files… →** (or click **Browse recovered files…** in the main window to open any existing recovery or `recup_dir` folder).
2. Filter by category (**All**, **Photos / JPG**, **RAW / ARW**, **Video**, **Other**), search by filename, toggle **Hide small (< 100 KB)** to skip carved camera thumbnails, or sort by name, size, file type, or EXIF date taken.
3. Click any item to inspect its preview and EXIF metadata (dimensions, capture date, camera, exposure); double-click for a zoomable full-size preview with keyboard navigation (`←`/`→`, `Space` to select).
4. Check the cards you want to keep (or use **Select all visible**), then click **Export selected →**.
5. Choose a destination folder and organization mode (**Flat folder**, **By file type**, or **By date taken** from EXIF) to copy selected files safely.

## Project structure

```text
RecoverX/
├── recoverx/
│   ├── __init__.py          # version
│   ├── __main__.py          # python -m recoverx
│   ├── app.py               # QApplication bootstrap
│   ├── browser.py           # file scan, JPG/ARW thumbnails, EXIF metadata, safe export
│   ├── disks.py             # diskutil: external & removable disks, volumes, (un)mount
│   ├── imaging.py           # destination checks + socket writer + sudo imaging job
│   ├── imaging_helper.py    # root helper: read-only raw copy, SHA-256, bad sectors
│   ├── recovery.py          # PhotoRec orchestration, presets, PTY progress, resume
│   ├── utils.py             # formatting, AppleScript quoting, Terminal launch
│   └── ui/
│       ├── styles.py
│       ├── widgets.py
│       ├── main_window.py
│       ├── imaging_dialog.py
│       ├── recovery_dialog.py
│       ├── browser_dialog.py
│       └── preview_dialog.py
├── requirements.txt
├── run.command
└── README.md
```

## Roadmap

- ~~v0.1: Dark GUI, external disk detection, image selection, recovery engine launching.~~
- ~~v0.2: Built-in disk imaging with device verification, progress and cancellation.~~
- ~~v0.3: PhotoRec job orchestration, live progress and file-type filtering.~~
- ~~v0.4: Recovered-file browser, JPG thumbnails, ARW previews, selection and export.~~
- v1.0: Standalone signed/notarized macOS app; Windows backend adapter.
