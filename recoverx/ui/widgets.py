"""Reusable building blocks for the RecoverX UI."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)


def set_role(widget, role):
    """Switch a widget's stylesheet variant (QSS `[role="..."]`) and re-polish it."""
    if widget.property("role") == role:
        return
    widget.setProperty("role", role)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def label(text="", name=None, wrap=False, selectable=False):
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    if wrap:
        lbl.setWordWrap(True)
    if selectable:
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lbl


def overline(text):
    lbl = label(text.upper(), "overline")
    font = lbl.font()
    font.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
    lbl.setFont(font)
    return lbl


def divider():
    line = QFrame()
    line.setObjectName("divider")
    return line


class Pill(QLabel):
    """Rounded status chip, e.g. "● 2 drives" or "● Installed"."""

    def __init__(self, text="", role=None):
        super().__init__(text)
        self.setObjectName("pill")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        if role:
            set_role(self, role)

    def set(self, text, role=None):
        self.setText(text)
        set_role(self, role)


class StepBadge(QLabel):
    def __init__(self, number):
        super().__init__(str(number))
        self.number = number
        self.setObjectName("stepNum")
        self.setAlignment(Qt.AlignCenter)

    def set_state(self, state):
        """state: 'pending' | 'active' | 'done'"""
        self.setText("✓" if state == "done" else str(self.number))
        set_role(self, None if state == "pending" else state)


class Card(QFrame):
    """Surface with an optional numbered header: [1] Title / subtitle."""

    def __init__(self, title=None, subtitle=None, number=None, margins=(20, 18, 20, 18), spacing=12):
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)
        self.badge = None
        if title:
            head = QHBoxLayout()
            head.setSpacing(12)
            if number is not None:
                self.badge = StepBadge(number)
                head.addWidget(self.badge, 0, Qt.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(3)
            self.title = label(title, "cardTitle")
            texts.addWidget(self.title)
            if subtitle:
                self.subtitle = label(subtitle, "muted", wrap=True)
                texts.addWidget(self.subtitle)
            head.addLayout(texts, 1)
            self.head = head
            self.body.addLayout(head)

    def add(self, widget, stretch=0, alignment=None):
        if alignment is not None:
            self.body.addWidget(widget, stretch, alignment)
        else:
            self.body.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout):
        self.body.addLayout(layout)
        return layout


class KeyValueGrid(QWidget):
    """Two-column grid of muted keys and values."""

    def __init__(self, rows=(), columns=1):
        super().__init__()
        self.setObjectName("transparent")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(9)
        self.columns = columns
        self.values = {}
        for i, (key, value, *mono) in enumerate(rows):
            self.add_row(i, key, value, bool(mono and mono[0]))

    def add_row(self, index, key, value, mono=False):
        r, c = divmod(index, self.columns)
        k = label(key, "key")
        v = label(value, "valueMono" if mono else "value", selectable=True)
        self.grid.addWidget(k, r, c * 2, Qt.AlignLeft | Qt.AlignVCenter)
        self.grid.addWidget(v, r, c * 2 + 1)
        self.grid.setColumnStretch(c * 2 + 1, 1)
        self.values[key] = v

    def set_value(self, key, value):
        self.values[key].setText(value)


class EmptyState(QWidget):
    def __init__(self, icon, title, text):
        super().__init__()
        self.setObjectName("transparent")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 30, 16, 30)
        lay.setSpacing(8)
        lay.addStretch()
        ic = label(icon, "emptyIcon")
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        self.title = label(title, "cardTitle")
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        self.text = label(text, "muted")
        self.text.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.text)
        lay.addStretch()

    def set(self, title, text):
        self.title.setText(title)
        self.text.setText(text)


class DriveRow(QWidget):
    """Content of one row in the drive list."""

    def __init__(self, disk, size_text):
        super().__init__()
        self.setObjectName("transparent")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 11, 12, 11)
        lay.setSpacing(12)
        kind = "SD" if any(s in disk.name.upper() for s in ("SD", "CARD", "READER")) else (
            "USB" if "USB" in disk.protocol.upper() else "EXT"
        )
        icon = label(kind, "driveIcon")
        icon.setAlignment(Qt.AlignCenter)
        lay.addWidget(icon)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        name = label(disk.name, "value")
        name.setStyleSheet("font-weight: 650;")
        texts.addWidget(name)
        sub = f"{size_text}  ·  {disk.id}  ·  {disk.protocol}" + ("  ·  read-only" if disk.readonly else "")
        texts.addWidget(label(sub, "small"))
        lay.addLayout(texts, 1)
