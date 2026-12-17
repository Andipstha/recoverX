"""RecoverX dark theme.

Colours are defined once here; widgets pick variants through the dynamic `role` property
(see widgets.set_role) instead of hard-coded inline styles.
"""

BG = "#0E1015"
SURFACE = "#161920"
SURFACE_2 = "#1C2029"
SURFACE_3 = "#232835"
BORDER = "#262B36"
BORDER_STRONG = "#353C4B"
TEXT = "#E8EAF0"
TEXT_DIM = "#B4BBC8"
MUTED = "#8189A0"
ACCENT = "#4C8DFF"
ACCENT_HOVER = "#64A0FF"
ACCENT_SOFT = "#1B2A45"
SUCCESS = "#4CC38A"
SUCCESS_SOFT = "#15302A"
WARNING = "#F5A524"
WARNING_SOFT = "#352812"
DANGER = "#F06A6A"
DANGER_SOFT = "#3A1C20"

DARK_STYLE = f"""
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; }}
QLabel, QCheckBox, QRadioButton {{ background: transparent; }}
QToolTip {{ background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 6px; }}

/* ---------- Surfaces ---------- */
QFrame#sidebar {{ background: {SURFACE}; border: none; border-right: 1px solid {BORDER}; }}
QFrame#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
QFrame#subcard {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#divider {{ background: {BORDER}; border: none; max-height: 1px; min-height: 1px; }}
QWidget#transparent {{ background: transparent; }}

/* ---------- Typography ---------- */
QLabel#brand {{ font-size: 19px; font-weight: 700; color: #FFFFFF; }}
QLabel#heading {{ font-size: 24px; font-weight: 700; color: #FFFFFF; }}
QLabel#cardTitle {{ font-size: 15px; font-weight: 650; color: #FFFFFF; }}
QLabel#overline {{ font-size: 11px; font-weight: 700; color: {MUTED}; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#dim {{ color: {TEXT_DIM}; }}
QLabel#small {{ color: {MUTED}; font-size: 12px; }}
QLabel#mono {{ font-family: Menlo, monospace; font-size: 12px; color: {TEXT_DIM}; }}
QLabel#key {{ color: {MUTED}; font-size: 12px; }}
QLabel#value {{ color: {TEXT}; font-size: 13px; }}
QLabel#valueMono {{ color: {TEXT}; font-family: Menlo, monospace; font-size: 12px; }}
QLabel#bigNumber {{ font-size: 28px; font-weight: 700; color: #FFFFFF; }}

QLabel[role="ok"] {{ color: {SUCCESS}; }}
QLabel[role="warn"] {{ color: {WARNING}; }}
QLabel[role="error"] {{ color: {DANGER}; }}
QLabel[role="info"] {{ color: {ACCENT_HOVER}; }}

/* ---------- Pills, badges, step numbers ---------- */
QLabel#pill {{ border-radius: 11px; padding: 4px 11px; font-size: 12px; font-weight: 650;
              background: {SURFACE_2}; color: {TEXT_DIM}; border: 1px solid {BORDER}; }}
QLabel#pill[role="ok"] {{ background: {SUCCESS_SOFT}; color: {SUCCESS}; border-color: #1F4A3C; }}
QLabel#pill[role="warn"] {{ background: {WARNING_SOFT}; color: {WARNING}; border-color: #4D3A16; }}
QLabel#pill[role="error"] {{ background: {DANGER_SOFT}; color: {DANGER}; border-color: #57262C; }}
QLabel#pill[role="info"] {{ background: {ACCENT_SOFT}; color: {ACCENT_HOVER}; border-color: #2A4370; }}

QLabel#stepNum {{ min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; border-radius: 13px;
                 background: {SURFACE_3}; color: {TEXT_DIM}; font-size: 12px; font-weight: 700; }}
QLabel#stepNum[role="active"] {{ background: {ACCENT}; color: #FFFFFF; }}
QLabel#stepNum[role="done"] {{ background: {SUCCESS_SOFT}; color: {SUCCESS}; }}

QLabel#stepTitle {{ color: {MUTED}; font-weight: 600; }}
QLabel#stepTitle[role="active"] {{ color: #FFFFFF; }}
QLabel#stepTitle[role="done"] {{ color: {TEXT_DIM}; }}

QLabel#driveIcon {{ min-width: 38px; max-width: 38px; min-height: 38px; max-height: 38px; border-radius: 10px;
                   background: {ACCENT_SOFT}; color: {ACCENT_HOVER}; font-size: 11px; font-weight: 800; }}
QLabel#emptyIcon {{ font-size: 34px; color: {BORDER_STRONG}; }}

/* ---------- Buttons ---------- */
QPushButton {{ background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; border-radius: 9px;
              padding: 9px 16px; font-weight: 600; }}
QPushButton:hover {{ background: #2B3242; border-color: #4A5568; }}
QPushButton:pressed {{ background: #20252F; }}
QPushButton:disabled {{ color: #5C6475; background: {SURFACE_2}; border-color: {BORDER}; }}

QPushButton#primary {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: #FFFFFF; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#primary:pressed {{ background: #3D7AE6; }}
QPushButton#primary:disabled {{ background: #1E2A40; border-color: #24324D; color: #5F7397; }}

QPushButton#ghost {{ background: transparent; border: 1px solid transparent; color: {TEXT_DIM}; padding: 6px 10px; }}
QPushButton#ghost:hover {{ background: {SURFACE_2}; border-color: {BORDER}; color: {TEXT}; }}

QPushButton#danger {{ background: {DANGER_SOFT}; border: 1px solid #5A2830; color: #FFC9CC; }}
QPushButton#danger:hover {{ background: #4A2228; }}
QPushButton#danger:disabled {{ background: {SURFACE_2}; border-color: {BORDER}; color: #5C6475; }}

QPushButton#chip {{ background: {SURFACE_2}; border: 1px solid {BORDER_STRONG}; border-radius: 16px;
                   padding: 6px 13px; font-size: 12px; font-weight: 600; color: {TEXT_DIM}; }}
QPushButton#chip:hover {{ background: {SURFACE_3}; border-color: #4A5568; color: {TEXT}; }}
QPushButton#chip:checked {{ background: {ACCENT_SOFT}; border: 1px solid {ACCENT}; color: {ACCENT_HOVER}; }}

/* ---------- Inputs ---------- */
QLineEdit, QComboBox {{ background: {BG}; border: 1px solid {BORDER_STRONG}; border-radius: 9px; padding: 8px 11px;
                        color: {TEXT}; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QLineEdit:read-only {{ color: {TEXT_DIM}; background: {SURFACE_2}; border-color: {BORDER}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: #5C6475; background: {SURFACE_2}; border-color: {BORDER}; }}
QLineEdit[role="ok"] {{ border-color: {SUCCESS}; }}

QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 26px; border: none; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER_STRONG};
                               border-radius: 8px; padding: 4px; outline: 0;
                               selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT}; }}

QCheckBox {{ spacing: 9px; color: {TEXT_DIM}; }}
QCheckBox:disabled {{ color: #5C6475; }}

/* ---------- Lists ---------- */
QListWidget {{ background: transparent; border: none; outline: 0; }}
QListWidget::item {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px; margin: 0 0 8px 0; }}
QListWidget::item:hover {{ border-color: {BORDER_STRONG}; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; border: 1px solid {ACCENT}; }}

/* ---------- Progress & splitter & scroll ---------- */
QProgressBar {{ background: {SURFACE_3}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px;
               text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QProgressBar[role="ok"]::chunk {{ background: {SUCCESS}; }}
QSplitter::handle {{ background: transparent; width: 14px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

/* ---------- Menus & plain text viewer ---------- */
QMenuBar {{ background: {SURFACE}; color: {TEXT}; border-bottom: 1px solid {BORDER}; padding: 2px 6px; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: {SURFACE_3}; }}
QMenu {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: #FFFFFF; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
QPlainTextEdit {{ background: {BG}; color: {TEXT_DIM}; border: 1px solid {BORDER}; border-radius: 10px;
                  padding: 12px; font-family: Menlo, Consolas, monospace; font-size: 12px; }}
"""
