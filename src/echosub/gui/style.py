"""Colors shared by EchoSub's windows."""

from PySide6.QtGui import QColor, QPalette

MUTED = QColor("#a9afba")
STYLE = """
QWidget { font-family: "Segoe UI"; font-size: 10pt; }
QComboBox, QAbstractSpinBox, QLineEdit { min-height: 30px; }
QTextEdit { font-size: 11pt; border: 1px solid #434854; border-radius: 6px; }
QPushButton { background: #2a2d35; border: 1px solid #434854; border-radius: 6px; padding: 6px 10px; }
QPushButton:hover { background: #343842; }
QPushButton:focus { border-color: #7aa7ff; }
QPushButton:checked { background: #31466f; border-color: #7aa7ff; }
QPushButton:disabled { color: #868b96; }
QPushButton#start { background: #2f6fed; border-color: #2f6fed; font-size: 12pt; font-weight: 600; padding: 10px; }
QPushButton#start:hover { background: #4680f2; }
QPushButton#start:disabled { background: #2a2d35; border-color: #434854; }
QPushButton#start[running="true"] { background: #a33a3a; border-color: #a33a3a; }
QLabel#status { font-size: 11pt; font-weight: 600; }
QLabel#status[failed="true"] { color: #ff9b9b; }
QLabel#note { color: #a9afba; }
QSlider { min-height: 24px; }
QRadioButton { font-weight: 600; spacing: 8px; }
QRadioButton::indicator { width: 14px; height: 14px; border-radius: 8px; border: 1px solid #a9afba; background: #2a2d35; }
QRadioButton::indicator:hover, QRadioButton::indicator:focus { border-color: #7aa7ff; }
QRadioButton::indicator:checked { width: 6px; height: 6px; border: 5px solid #7aa7ff; background: #1b1d22; }
QRadioButton:focus { color: #cfe0ff; }
"""


def dark_palette() -> QPalette:
    """Boxes and arrows drawn by Qt itself follow this; a style sheet would hide their arrows."""
    palette, role = QPalette(), QPalette.ColorRole
    for r, color in ((role.Window, "#1b1d22"), (role.WindowText, "#e8eaed"), (role.Base, "#2a2d35"), (role.Text, "#e8eaed"),
                     (role.Button, "#3a3f4a"), (role.ButtonText, "#e8eaed"), (role.Highlight, "#2f6fed"),
                     (role.HighlightedText, "#ffffff"), (role.Accent, "#7aa7ff")):
        palette.setColor(r, QColor(color))
    return palette
