"""About, third-party licenses, and support dialog for RecoverX."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from .. import __version__
from .styles import DARK_STYLE
from .widgets import Card, KeyValueGrid, Pill, label

DEVELOPER_NAME = "Sandip Shrestha"
DEVELOPER_URL = "https://github.com/Andipstha"
GITHUB_URL = "https://github.com/Andipstha/recoverX"
WEBSITE_URL = "https://andipstha.github.io/recoverX/"
LICENSE_URL = "https://github.com/Andipstha/recoverX/blob/main/LICENSE"
BUY_ME_A_COFFEE_URL = "https://buymeacoffee.com/andipstha"
BUY_ME_A_MOMO_URL = "https://buymemomo.com/Andipstha"


def open_url(url: str) -> bool:
    """Open an external URL in the user's default browser."""
    return QDesktopServices.openUrl(QUrl(url))


def _find_asset_path(rel_bundle: str, rel_repo: str) -> str:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, rel_bundle))
    repo_root = Path(__file__).resolve().parents[2]
    candidates.append(str(repo_root / rel_repo))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return ""


def _read_third_party_notices() -> str:
    path = _find_asset_path(
        os.path.join("licenses", "THIRD_PARTY_LICENSES.txt"),
        os.path.join("packaging", "THIRD_PARTY_LICENSES.txt"),
    )
    if path:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read().strip()
        except OSError:
            pass
    return (
        "RecoverX Third-Party Software Notices\n"
        "====================================\n\n"
        "1. TestDisk & PhotoRec (CGSecurity) — GPL-2.0-or-later\n"
        "2. PySide6 / Qt for Python (The Qt Company) — LGPL-3.0\n"
        "3. Pillow (PIL Fork) — HPND\n"
    )


class ThirdPartyDialog(QDialog):
    """Scrollable viewer for bundled open-source notices."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Third-Party Licenses")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.resize(580, 420)
        self.setMinimumSize(460, 320)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        root.addWidget(label("Third-Party Software Notices", "heading"))
        root.addWidget(label("Open-source engines and libraries used by RecoverX.", "muted", wrap=True))

        viewer = QPlainTextEdit()
        viewer.setReadOnly(True)
        viewer.setPlainText(_read_third_party_notices())
        root.addWidget(viewer, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setMinimumHeight(36)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)


class AboutDialog(QDialog):
    """App information, developer credits, licenses, and support links."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About RecoverX")
        self.setModal(True)
        self.setStyleSheet(DARK_STYLE)
        self.setFixedWidth(540)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(16)

        # Header
        head = QHBoxLayout()
        head.setSpacing(14)

        icon_label = QLabel()
        icon_label.setFixedSize(56, 56)
        icon_label.setAlignment(Qt.AlignCenter)
        icon_path = _find_asset_path(
            os.path.join("assets", "RecoverX.png"),
            os.path.join("packaging", "assets", "RecoverX.png"),
        )
        pix = QPixmap(icon_path) if icon_path else QPixmap()
        if not pix.isNull():
            icon_label.setPixmap(pix.scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            icon_label.setText("◈")
            icon_label.setObjectName("brand")
        head.addWidget(icon_label, 0, Qt.AlignTop)

        titles = QVBoxLayout()
        titles.setSpacing(4)
        top_line = QHBoxLayout()
        top_line.setSpacing(10)
        top_line.addWidget(label("RecoverX", "heading"))
        top_line.addWidget(Pill(f"v{__version__}", "info"), 0, Qt.AlignVCenter)
        top_line.addStretch()
        titles.addLayout(top_line)
        titles.addWidget(label(
            "Safe read-only disk imaging, PhotoRec carving, and JPG/RAW recovery browser.",
            "muted", wrap=True,
        ))
        head.addLayout(titles, 1)
        root.addLayout(head)

        # Project details card
        info_card = Card("Project details")
        grid = KeyValueGrid([
            ("Developer", DEVELOPER_NAME),
            ("License", "MIT License"),
            ("Engine", "TestDisk & PhotoRec 7.2"),
            ("Platforms", "macOS 12+ & Windows 10/11"),
        ])
        info_card.add(grid)

        links_row = QHBoxLayout()
        links_row.setSpacing(8)
        web_btn = QPushButton("Website")
        gh_btn = QPushButton("GitHub")
        lic_btn = QPushButton("Third-Party Licenses")
        web_btn.clicked.connect(lambda: open_url(WEBSITE_URL))
        gh_btn.clicked.connect(lambda: open_url(GITHUB_URL))
        lic_btn.clicked.connect(self._open_licenses)
        for btn in (web_btn, gh_btn, lic_btn):
            btn.setMinimumHeight(34)
            btn.setCursor(Qt.PointingHandCursor)
            links_row.addWidget(btn)
        info_card.add_layout(links_row)
        root.addWidget(info_card)

        # Support card
        support_card = Card("Support development")
        support_card.add(label(
            "RecoverX is free and open source. If it helped recover your photos, consider supporting development:",
            "dim", wrap=True,
        ))
        sup_row = QHBoxLayout()
        sup_row.setSpacing(10)

        coffee_btn = QPushButton("☕  Buy Me a Coffee")
        coffee_btn.setObjectName("primary")
        coffee_btn.setMinimumHeight(38)
        coffee_btn.setCursor(Qt.PointingHandCursor)
        coffee_btn.clicked.connect(lambda: open_url(BUY_ME_A_COFFEE_URL))

        momo_btn = QPushButton("🥟  Buy Me a Momo")
        momo_btn.setMinimumHeight(38)
        momo_btn.setCursor(Qt.PointingHandCursor)
        momo_btn.clicked.connect(lambda: open_url(BUY_ME_A_MOMO_URL))

        sup_row.addWidget(coffee_btn, 1)
        sup_row.addWidget(momo_btn, 1)
        support_card.add_layout(sup_row)
        root.addWidget(support_card)

        # Footer
        footer = QHBoxLayout()
        dev_btn = QPushButton(f"Developed by {DEVELOPER_NAME}")
        dev_btn.setObjectName("ghost")
        dev_btn.setCursor(Qt.PointingHandCursor)
        dev_btn.clicked.connect(lambda: open_url(DEVELOPER_URL))
        footer.addWidget(dev_btn)
        footer.addStretch()

        close_btn = QPushButton("Close")
        close_btn.setMinimumHeight(36)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _open_licenses(self):
        ThirdPartyDialog(self).exec()
