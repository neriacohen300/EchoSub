"""How subtitles look. Every change shows on the screen at once."""

from collections.abc import Callable
from dataclasses import fields

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QFontComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QSpinBox, QWidget)

from ..config import LIMITS, Settings
from ..overlay.window import SubtitleWindow
from ..texts import tr
from .style import STYLE, dark_palette

EDGES = ((tr("None"), "none"), (tr("Outline"), "outline"), (tr("Shadow"), "shadow"))
_STANDARD = {f.name: f.default for f in fields(Settings)}
PRESETS = {
    tr("Classic"): {},
    tr("Cinema"): {"text_color": "#ffe14d", "box_opacity": 0},
    tr("Soft"): {"edge": "shadow", "box_opacity": 0, "bold": False},
    tr("Large and clear"): {"font_size": 44, "box_opacity": 90, "edge": "none"},
    tr("Light box"): {"text_color": "#16181d", "box_color": "#ffffff", "box_opacity": 88, "edge": "none"},
}
DESIGN = ("font", "font_size", "bold", "text_color", "edge", "box_color", "box_opacity", "opacity", "width")


class ColorButton(QPushButton):
    def __init__(self, name: str, color: str, chosen: Callable[[str], None]):
        super().__init__()
        self._name, self._chosen = name, chosen
        self.setAccessibleName(name)
        self.show_color(color)
        self.clicked.connect(self._choose)

    def show_color(self, color: str) -> None:
        self.color = color
        self.setText(f"\u200e{color.upper()}")  # the mark keeps # in front in a window from right to left
        self.setAccessibleDescription(color.upper())  # screen readers say the name instead of the text
        ink = "#000000" if QColor(color).lightnessF() > 0.5 else "#ffffff"
        self.setStyleSheet(f"background: {color}; color: {ink};")

    def _choose(self) -> None:
        color = QColorDialog.getColor(QColor(self.color), self, self._name)
        if color.isValid():
            self.show_color(color.name())
            self._chosen(color.name())


class DesignDialog(QDialog):
    def __init__(self, settings: Settings, save: Callable[[], None], overlay: SubtitleWindow, parent: QWidget | None = None):
        super().__init__(parent)
        self._settings, self._save, self._overlay = settings, save, overlay
        self._filling = True  # the boxes write back while they are being set
        self.setWindowTitle(tr("Subtitle design"))
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)
        self.presets = QHBoxLayout()
        self.presets.setSpacing(8)
        for name in PRESETS:
            button = QPushButton(name, autoDefault=False)
            button.clicked.connect(lambda _=False, n=name: self.use_preset(n))
            self.presets.addWidget(button)
        s = settings
        self.font_box = QFontComboBox()
        self.font_box.currentFontChanged.connect(lambda f: self._set("font", f.family()))
        self.size_box = QSpinBox(minimum=LIMITS["font_size"][0], maximum=LIMITS["font_size"][1], singleStep=2, suffix=tr(" pt"))
        self.size_box.valueChanged.connect(lambda v: self._set("font_size", v))
        self.bold = QCheckBox(tr("Bold"))
        self.bold.toggled.connect(lambda v: self._set("bold", v))
        self.text = ColorButton(tr("Text color"), s.text_color, lambda c: self._set("text_color", c))
        self.edge = QComboBox()
        for text, code in EDGES:
            self.edge.addItem(text, code)
        self.edge.currentIndexChanged.connect(lambda _: self._set("edge", self.edge.currentData()))
        self.box = ColorButton(tr("Box color"), s.box_color, lambda c: self._set("box_color", c))
        self.sliders: dict[str, QSlider] = {}
        grid = QGridLayout(self)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setVerticalSpacing(7)  # with this it fits a 1366 x 768 screen at 150%
        grid.addLayout(self.presets, 0, 0, 1, 2)
        rows = [(tr("&Font"), self.font_box), (tr("&Size"), self.size_box), ("", self.bold), (tr("&Text color"), self.text), (tr("Letter &edge"), self.edge), (tr("&Box color"), self.box)]
        rows += [(text, self._slider(name)) for text, name in ((tr("B&ox opacity"), "box_opacity"), (tr("O&verall opacity"), "opacity"), (tr("&Width"), "width"))]
        for i, (text, widget) in enumerate(rows, 1):
            if text:
                label = QLabel(text)
                control = widget.focusProxy() or widget  # a slider stands in a line with its number
                label.setBuddy(control)
                control.setAccessibleName(text.replace("&", ""))
                grid.addWidget(label, i, 0)
            grid.addWidget(widget, i, 1)
        done = QPushButton(tr("Done"), objectName="start", default=True)
        done.clicked.connect(self.accept)
        grid.addWidget(done, len(rows) + 1, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        self._show_settings()
        overlay.set_preview(True)
        self.finished.connect(lambda _: overlay.set_preview(False))

    def _slider(self, name: str) -> QWidget:
        low, high = LIMITS[name]
        slider, value, holder = QSlider(Qt.Orientation.Horizontal, minimum=low, maximum=high), QLabel(), QWidget()
        value.setMinimumWidth(44)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider.valueChanged.connect(lambda v: (value.setText(f"{v} %"), self._set(name, v)))
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(slider, 1)
        line.addWidget(value)
        value.setText(f"{slider.value()} %")
        holder.setFocusProxy(slider)
        self.sliders[name] = slider
        return holder

    def _show_settings(self) -> None:
        self._filling = True
        values = {name: getattr(self._settings, name) for name in DESIGN}
        self.font_box.setCurrentFont(QFont(values["font"]))
        self.size_box.setValue(values["font_size"])
        self.bold.setChecked(values["bold"])
        self.text.show_color(values["text_color"])
        self.edge.setCurrentIndex(self.edge.findData(values["edge"]))
        self.box.show_color(values["box_color"])
        for name, slider in self.sliders.items():
            slider.setValue(values[name])
        self._filling = False
        self._overlay.place()

    def use_preset(self, name: str) -> None:
        for key in DESIGN:
            setattr(self._settings, key, PRESETS[name].get(key, _STANDARD[key]))
        self._show_settings()
        self._save()

    def _set(self, name: str, value) -> None:
        if self._filling:
            return
        if getattr(self._settings, name) != value:
            setattr(self._settings, name, value)
            self._save()
        self._overlay.place()
