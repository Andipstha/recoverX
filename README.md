# RecoverX — macOS MVP

A dark-mode desktop GUI for identifying external disks and launching PhotoRec/TestDisk against a **disk image**.

## Safety scope of v0.1

- Detects external physical disks using `diskutil`.
- Displays device identifiers and capacity.
- Does **not** write to, repair, unmount, or scan a live source disk.
- Lets you select an existing disk image.
- Launches PhotoRec or TestDisk in Terminal against that image.
- Requires recovered files to be saved to a different destination.

This is an early MVP, not a forensic-grade write blocker. macOS may mount an inserted SD card automatically. For important evidence, use a hardware write blocker and make an image before recovery.

## Requirements

- macOS 12 or newer recommended
- Python 3.10+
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

## Create a disk image safely

The MVP intentionally does not automate raw disk imaging yet. Confirm the correct device identifier with:

```bash
diskutil list
diskutil info /dev/diskN
```

For valuable data, use a hardware write blocker. If you proceed without one, stop using the card, avoid opening it in Finder, and make a full image to a different drive. A raw image operation requires administrator privileges and the correct device path; choosing the wrong path can overwrite data. Do not run an imaging command until the source and destination have been independently verified.

## Photo recovery

1. Choose a disk image (`.dd`, `.img`, `.dmg`, or `.bin`).
2. Choose a destination on a different drive.
3. Click **Launch PhotoRec on image**.
4. In PhotoRec, select the image/partition and choose file types such as JPG and Sony ARW if available.
5. Choose the separate destination folder. Never recover to the source SD card.

PhotoRec's terminal interface is intentionally retained in this MVP because it is a mature recovery engine and its interactive options vary by version.

## Project structure

```text
RecoverX/
├── recoverx/
│   └── app.py
├── requirements.txt
├── run.command
└── README.md
```

## Next milestones

- v0.2: Disk imaging workflow with explicit device verification, progress, cancellation, and image validation.
- v0.3: PhotoRec job orchestration and live progress.
- v0.4: Recovered-file browser, JPG thumbnails, ARW metadata/preview.
- v0.5: TestDisk read-only analysis integration.
- v1.0: Signed/notarized macOS app; Windows backend adapter.# recoverX
