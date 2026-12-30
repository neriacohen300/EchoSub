"""Colors shared by EchoSub's windows."""

from PySide6.QtCore import Qt, QTranslator
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from ..hebrew import QT
from ..languages import RIGHT_TO_LEFT
from ..texts import LANGUAGE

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
QLabel#heading { font-size: 12pt; font-weight: 600; padding-top: 14px; }
QLabel#last { background: #23262d; border-radius: 6px; padding: 8px 12px; font-size: 11pt; }
QFrame#side { background: #16181c; border-right: 1px solid #30343d; }
QFrame#row { border: 0; border-bottom: 1px solid #30343d; }
QFrame#tile { background: #23262d; border-radius: 6px; }
QPushButton#nav { background: transparent; border: 1px solid transparent; text-align: left; padding: 9px 10px; }
QPushButton#nav:hover { background: #2a2d35; }
QPushButton#nav:focus { border-color: #7aa7ff; }
QPushButton#nav:checked { background: #31466f; }
QPushButton#card { padding: 0; }
QLabel#cardtitle { font-weight: 600; }
QPushButton[failed="true"] { border-color: #ff9b9b; }
QSlider { min-height: 24px; }
QRadioButton { font-weight: 600; spacing: 8px; }
QRadioButton::indicator { width: 14px; height: 14px; border-radius: 8px; border: 1px solid #a9afba; background: #2a2d35; }
QRadioButton::indicator:hover, QRadioButton::indicator:focus { border-color: #7aa7ff; }
QRadioButton::indicator:checked { width: 6px; height: 6px; border: 5px solid #7aa7ff; background: #1b1d22; }
QRadioButton:focus { color: #cfe0ff; }
"""


def use_dark(app: QApplication) -> None:
    """For the whole program, whatever Windows uses: its own colors would win in some controls, and fill boxes that are not ticked."""
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # also the title bars
    app.setPalette(dark_palette())


def dark_palette() -> QPalette:
    """Boxes and arrows drawn by Qt itself follow this; a style sheet would hide their arrows."""
    palette, role = QPalette(), QPalette.ColorRole
    for r, color in ((role.Window, "#1b1d22"), (role.WindowText, "#e8eaed"), (role.Base, "#2a2d35"), (role.Text, "#e8eaed"),
                     (role.Button, "#3a3f4a"), (role.ButtonText, "#e8eaed"), (role.Highlight, "#2f6fed"),
                     (role.HighlightedText, "#ffffff"), (role.Accent, "#7aa7ff"), (role.PlaceholderText, "#a9afba")):
        palette.setColor(r, QColor(color))
    return palette


class _Qt(QTranslator):
    """Hebrew for the few texts that come from Qt itself."""

    def translate(self, _context, text, _what=None, _count=-1) -> str:
        return QT.get(text, "")

    def isEmpty(self) -> bool:
        return False


def speak(app: QApplication) -> None:
    """Turns every window round for a language that is written from right to left."""
    if LANGUAGE in RIGHT_TO_LEFT:
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        app.installTranslator(_Qt(app))
