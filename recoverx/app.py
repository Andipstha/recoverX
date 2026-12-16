import os
import sys
import plistlib
import shutil
import subprocess
import shlex
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QListWidget, QListWidgetItem, QFileDialog,
    QMessageBox, QLineEdit, QProgressBar, QSplitter
)

APP_NAME = "RecoverX"

DARK_STYLE = """
QMainWindow, QWidget { background: #111318; color: #E8EAF0; font-family: -apple-system, BlinkMacSystemFont, 'SF Pro Display', Arial; }
QFrame#sidebar { background: #171A21; border-right: 1px solid #292D37; }
QFrame#panel { background: #191D25; border: 1px solid #2A2F3A; border-radius: 13px; }
QLabel#muted { color: #9299A8; }
QLabel#heading { font-size: 25px; font-weight: 700; }
QLabel#section { font-size: 14px; font-weight: 650; }
QPushButton { background: #252B36; color: #E9EDF5; border: 1px solid #343B49; border-radius: 9px; padding: 10px 14px; font-weight: 600; }
QPushButton:hover { background: #303847; border-color: #52627B; }
QPushButton#primary { background: #3979E8; border: 1px solid #3979E8; color: white; }
QPushButton#primary:hover { background: #4B89F5; }
QPushButton:disabled { color: #707887; background: #20242C; border-color: #2A2F38; }
QListWidget { background: #141820; border: 1px solid #2A2F3A; border-radius: 10px; padding: 5px; outline: 0; }
QListWidget::item { padding: 13px; border-radius: 7px; }
QListWidget::item:selected { background: #253B5F; border: 1px solid #386BB2; }
QLineEdit { background: #11151C; border: 1px solid #343B49; border-radius: 8px; padding: 10px; color: #E8EAF0; }
QProgressBar { background: #252B36; border: none; border-radius: 5px; height: 8px; text-align: center; }
QProgressBar::chunk { background: #3979E8; border-radius: 5px; }
"""

def human_size(n):
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(n)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1024

def run_plist(args):
    result = subprocess.run(args, capture_output=True, check=True)
    return plistlib.loads(result.stdout)

class DiskWorker(QThread):
    found = Signal(list)
    failed = Signal(str)

    def run(self):
        try:
            data = run_plist(["diskutil", "list", "-plist"])
            disks = []
            for identifier in data.get("WholeDisks", []):
                try:
                    info = run_plist(["diskutil", "info", "-plist", f"/dev/{identifier}"])
                    if info.get("Internal", False):
                        continue
                    if not info.get("Whole", True):
                        continue
                    disks.append({
                        "id": identifier,
                        "name": info.get("MediaName") or info.get("VolumeName") or "External disk",
                        "size": int(info.get("TotalSize", 0)),
                        "protocol": info.get("Protocol") or info.get("BusProtocol") or "External",
                        "readonly": bool(info.get("ReadOnly", False)),
                        "device": f"/dev/{identifier}",
                        "raw": f"/dev/r{identifier}",
                    })
                except Exception:
                    continue
            self.found.emit(disks)
        except Exception as exc:
            self.failed.emit(str(exc))

class RecoverX(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RecoverX")
        self.resize(1120, 760)
        self.setMinimumSize(900, 620)
        self.disks = []
        self.image_path = ""
        self.output_path = str(Path.home() / "Desktop" / "RecoverX-Recovered")
        self.worker = None
        self.build_ui()
        self.refresh_disks()
        self.check_engines()

    def build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(20, 24, 20, 20)
        brand = QLabel("◈  RecoverX")
        brand.setStyleSheet("font-size: 21px; font-weight: 750; color: #FFFFFF;")
        side.addWidget(brand)
        side.addSpacing(28)
        for label in ["Overview", "Drive Manager", "Recovery", "Settings"]:
            item = QLabel(("●  " if label == "Overview" else "   ") + label)
            item.setStyleSheet("padding: 10px 4px; color: #AAB2C1; font-weight: 600;" if label != "Overview" else "padding: 10px 4px; color: #78AEFF; font-weight: 700;")
            side.addWidget(item)
        side.addStretch()
        safe = QLabel("●  SAFE WORKFLOW\n\nRecoverX does not write to\nsource disks in this MVP.")
        safe.setObjectName("muted")
        safe.setStyleSheet("background:#202630; border-radius:10px; padding:12px; font-size:11px;")
        side.addWidget(safe)
        outer.addWidget(sidebar)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(30, 25, 30, 24)
        layout.setSpacing(18)
        top = QHBoxLayout()
        titlebox = QVBoxLayout()
        title = QLabel("Recovery workspace")
        title.setObjectName("heading")
        subtitle = QLabel("Inspect external storage and recover from a disk image.")
        subtitle.setObjectName("muted")
        titlebox.addWidget(title)
        titlebox.addWidget(subtitle)
        top.addLayout(titlebox)
        top.addStretch()
        self.status = QLabel("●  Initializing")
        self.status.setStyleSheet("color:#7FC99A; font-weight:650;")
        top.addWidget(self.status)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)
        left = QFrame()
        left.setObjectName("panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(17, 16, 17, 16)
        row = QHBoxLayout()
        row.addWidget(QLabel("External drives"))
        row.addStretch()
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh_disks)
        row.addWidget(refresh)
        ll.addLayout(row)
        self.disk_list = QListWidget()
        self.disk_list.currentRowChanged.connect(self.select_disk)
        ll.addWidget(self.disk_list, 1)
        self.disk_detail = QLabel("Connect an SD card or external drive.")
        self.disk_detail.setObjectName("muted")
        self.disk_detail.setWordWrap(True)
        ll.addWidget(self.disk_detail)
        splitter.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        image_panel = QFrame()
        image_panel.setObjectName("panel")
        ip = QVBoxLayout(image_panel)
        ip.setContentsMargins(18, 17, 18, 17)
        section1 = QLabel("01  ·  Recovery source")
        section1.setObjectName("section")
        ip.addWidget(section1)
        note = QLabel("For maximum safety, scan a sector-by-sector image instead of the original SD card.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        ip.addWidget(note)
        self.image_line = QLineEdit()
        self.image_line.setPlaceholderText("Choose a disk image (.dd, .img, .dmg)…")
        self.image_line.setReadOnly(True)
        ip.addWidget(self.image_line)
        choose = QPushButton("Choose disk image")
        choose.clicked.connect(self.choose_image)
        ip.addWidget(choose, alignment=Qt.AlignLeft)
        rl.addWidget(image_panel)

        output_panel = QFrame()
        output_panel.setObjectName("panel")
        op = QVBoxLayout(output_panel)
        op.setContentsMargins(18, 17, 18, 17)
        section2 = QLabel("02  ·  Recovery destination")
        section2.setObjectName("section")
        op.addWidget(section2)
        outnote = QLabel("Recovered files must be saved to a different drive or volume.")
        outnote.setObjectName("muted")
        outnote.setWordWrap(True)
        op.addWidget(outnote)
        self.output_line = QLineEdit(self.output_path)
        self.output_line.setReadOnly(True)
        op.addWidget(self.output_line)
        outbtn = QPushButton("Choose destination")
        outbtn.clicked.connect(self.choose_output)
        op.addWidget(outbtn, alignment=Qt.AlignLeft)
        rl.addWidget(output_panel)

        engine_panel = QFrame()
        engine_panel.setObjectName("panel")
        ep = QVBoxLayout(engine_panel)
        ep.setContentsMargins(18, 17, 18, 17)
        section3 = QLabel("03  ·  Recovery engine")
        section3.setObjectName("section")
        ep.addWidget(section3)
        self.photorec_status = QLabel("PhotoRec: checking…")
        self.photorec_status.setObjectName("muted")
        self.testdisk_status = QLabel("TestDisk: checking…")
        self.testdisk_status.setObjectName("muted")
        ep.addWidget(self.photorec_status)
        ep.addWidget(self.testdisk_status)
        self.launch_btn = QPushButton("Launch PhotoRec on image  →")
        self.launch_btn.setObjectName("primary")
        self.launch_btn.clicked.connect(self.launch_photorec)
        ep.addWidget(self.launch_btn)
        self.testdisk_btn = QPushButton("Open TestDisk partition analysis")
        self.testdisk_btn.clicked.connect(self.launch_testdisk)
        ep.addWidget(self.testdisk_btn)
        rl.addWidget(engine_panel)
        rl.addStretch()
        splitter.addWidget(right)
        splitter.setSizes([390, 650])
        layout.addWidget(splitter, 1)

        warning = QLabel("Safety: this MVP never runs TestDisk Write or scans a live source disk. PhotoRec opens in Terminal for the selected image.")
        warning.setObjectName("muted")
        warning.setWordWrap(True)
        warning.setStyleSheet("font-size:11px; padding:8px 2px;")
        layout.addWidget(warning)
        outer.addWidget(content, 1)
        self.setStyleSheet(DARK_STYLE)

    def refresh_disks(self):
        self.status.setText("●  Detecting drives…")
        self.disk_list.clear()
        self.disk_detail.setText("Checking connected external disks…")
        self.worker = DiskWorker()
        self.worker.found.connect(self.show_disks)
        self.worker.failed.connect(self.disk_error)
        self.worker.start()

    def show_disks(self, disks):
        self.disks = disks
        self.disk_list.clear()
        for disk in disks:
            label = f"{disk['name']}\n{human_size(disk['size'])}  ·  {disk['id']}  ·  {disk['protocol']}"
            self.disk_list.addItem(QListWidgetItem(label))
        self.status.setText(f"●  {len(disks)} external drive(s) found")
        if not disks:
            self.disk_detail.setText("No external physical disks detected. Connect your SD card reader and refresh.")
        else:
            self.disk_list.setCurrentRow(0)

    def disk_error(self, message):
        self.status.setText("●  Disk detection failed")
        self.disk_detail.setText(message)

    def select_disk(self, row):
        if row < 0 or row >= len(self.disks):
            return
        d = self.disks[row]
        ro = "Read-only flag reported" if d["readonly"] else "Not marked read-only by macOS"
        self.disk_detail.setText(
            f"Device: {d['device']}\\nRaw device: {d['raw']}\\nCapacity: {human_size(d['size'])}\\n{ro}\\n\\n"
            "This is identification only. RecoverX will not scan or write to this live disk."
        )

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select disk image", str(Path.home()), "Disk images (*.dd *.img *.dmg *.bin);;All files (*)")
        if path:
            self.image_path = path
            self.image_line.setText(path)
            self.check_engines()

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self, "Choose recovery destination", self.output_path)
        if path:
            self.output_path = path
            self.output_line.setText(path)

    def find_tool(self, name):
        return shutil.which(name)

    def check_engines(self):
        p = self.find_tool("photorec")
        t = self.find_tool("testdisk")
        self.photorec_path = p
        self.testdisk_path = t
        self.photorec_status.setText("●  PhotoRec: installed" if p else "○  PhotoRec: not found — install with Homebrew")
        self.testdisk_status.setText("●  TestDisk: installed" if t else "○  TestDisk: not found — install with Homebrew")
        self.launch_btn.setEnabled(bool(p) and bool(self.image_path))
        self.testdisk_btn.setEnabled(bool(t))

    def terminal_command(self, command):
        # AppleScript passes a safely quoted command to Terminal.
        script = 'tell application "Terminal" to do script ' + self.applescript_quote(command)
        subprocess.Popen(["osascript", "-e", script])

    @staticmethod
    def applescript_quote(value):
        escaped = value.replace("\\\\", "\\\\\\\\").replace('"', '\\\\"')
        return '"' + escaped + '"'

    def launch_photorec(self):
        if not self.image_path or not Path(self.image_path).is_file():
            QMessageBox.warning(self, "Select an image", "Choose an existing disk image first.")
            return
        if not self.photorec_path:
            QMessageBox.warning(self, "PhotoRec not found", "Install it with: brew install testdisk")
            return
        Path(self.output_path).mkdir(parents=True, exist_ok=True)
        command = f"{shlex.quote(self.photorec_path)} {shlex.quote(self.image_path)}"
        self.terminal_command(command)
        QMessageBox.information(
            self, "PhotoRec launched",
            "PhotoRec has opened in Terminal with your disk image.\\n\\n"
            "In PhotoRec, select the appropriate partition or whole image, choose file types (JPG and Sony ARW if listed), "
            "then choose a recovery destination on a different drive. Do not choose the original SD card."
        )

    def launch_testdisk(self):
        if not self.testdisk_path:
            QMessageBox.warning(self, "TestDisk not found", "Install it with: brew install testdisk")
            return
        if not self.image_path:
            QMessageBox.warning(self, "Image recommended", "Choose a disk image first. For safety, do not analyze the live SD card.")
            return
        self.terminal_command(f"{shlex.quote(self.testdisk_path)} {shlex.quote(self.image_path)}")
        QMessageBox.information(self, "TestDisk launched", "TestDisk opened against the disk image. Do not select Write; use Analyse / Quick Search only.")

def main():
    if sys.platform != "darwin":
        print("RecoverX MVP currently supports macOS only.")
        sys.exit(1)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont(".AppleSystemUIFont", 10))
    window = RecoverX()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()