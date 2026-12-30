"""Pieces of the main window."""

import sys

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractSpinBox, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..hotkeys import written
from ..texts import aligned, tr


if sys.platform != "win32":
    from ..x11_keys import code_of


def _drawn(p: QPainter, name: str) -> None:
    """The three pictures beside the pages, 64 wide, where Windows' font is not there."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor("#e8eaed"), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "home":
        p.drawPolyline([QPointF(*at) for at in ((6, 31), (32, 8), (58, 31))])
        p.drawPolyline([QPointF(*at) for at in ((14, 27), (14, 56), (26, 56), (26, 39), (38, 39), (38, 56), (50, 56), (50, 27))])
    elif name == "transcript":
        p.drawRoundedRect(QRectF(12, 7, 40, 50), 5, 5)
        for y, end in ((21, 42), (32, 42), (43, 33)):
            p.drawLine(QPointF(22, y), QPointF(end, y))
    else:
        for y, knob in ((14, 42), (32, 20), (50, 36)):
            p.drawLine(QPointF(7, y), QPointF(57, y))
            p.setBrush(QColor("#1b1d22"))
            p.drawEllipse(QPointF(knob, y), 6.5, 6.5)


def icon(name: str, glyph: str) -> QIcon:
    """From the icon font that comes with Windows 10 and 11. Without it, a drawn one."""
    picture = QPixmap(64, 64)
    picture.fill(Qt.GlobalColor.transparent)
    if not {"Segoe Fluent Icons", "Segoe MDL2 Assets"} & set(QFontDatabase.families()):
        p = QPainter(picture)
        _drawn(p, name)
        p.end()
        return QIcon(picture)
    font = QFont()
    font.setFamilies(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
    font.setPixelSize(56)
    font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)  # or Qt looks through all fonts for a substitute: 0.3 s at every start
    p = QPainter(picture)
    p.setFont(font)
    p.setPen("#e8eaed")
    p.drawText(QRect(0, 0, 64, 64), Qt.AlignmentFlag.AlignCenter, glyph)
    p.end()
    return QIcon(picture)


def heading(text: str) -> QLabel:
    return QLabel(aligned(text), objectName="heading", indent=0)


class Tick(QCheckBox):
    """A box without text whose outline can be seen on the dark window."""

    def sizeHint(self) -> QSize:
        return QSize(22, 22)

    minimumSizeHint = sizeHint

    def hitButton(self, _at) -> bool:
        return True

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        p.setPen(QPen(QColor("#cfe0ff" if self.hasFocus() else "#7aa7ff" if on or self.underMouse() else "#a9afba"), 2 if self.hasFocus() else 1))
        p.setBrush(QColor("#2f6fed" if on else "#2a2d35"))
        box = QRectF(2, (self.height() - 18) / 2, 18, 18)
        p.drawRoundedRect(box, 4, 4)
        if on:
            p.setPen(QPen(QColor("#ffffff"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline([box.topLeft() + QPointF(x, y) for x, y in ((4.5, 9.5), (7.8, 12.8), (13.5, 5.8))])


class Row(QFrame):
    """What a setting is called, and its control at the right."""

    def __init__(self, text: str, control: QWidget, tip: str = ""):
        super().__init__(objectName="row")
        self._control = control
        self.label = QLabel(text)
        self.label.setBuddy(control)
        self.setToolTip(tip)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 7, 0, 7)
        line.setSpacing(12)
        line.addWidget(self.label)
        line.addStretch(1)
        line.addWidget(control)

    def mouseReleaseEvent(self, event) -> None:
        """A click beside a small box counts too."""
        if isinstance(self._control, QCheckBox) and self.rect().contains(event.position().toPoint()):
            self._control.click()


class Tile(QFrame):
    def __init__(self, title: str, tip: str = ""):
        super().__init__(objectName="tile")
        self.setToolTip(tip)
        self.value = QLabel("–", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.value.setAccessibleName(title)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 8, 12, 8)
        box.setSpacing(2)
        box.addWidget(QLabel(title, objectName="note"))
        box.addWidget(self.value)

    def show_value(self, text: str) -> None:
        if (text := aligned(text)) != self.value.text():
            self.value.setText(text)


class Card(QPushButton):
    def __init__(self, title: str, about: str):
        super().__init__(objectName="card", checkable=True, accessibleName=title, accessibleDescription=about)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 8, 12, 8)
        box.setSpacing(0)
        for text, name in ((title, "cardtitle"), (about, "note")):
            label = QLabel(aligned(text), objectName=name)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            box.addWidget(label)

    def sizeHint(self):
        return self.layout().sizeHint()

    minimumSizeHint = sizeHint


class Cards(QWidget):
    """One of a few things, each with a word about it. Used like a QComboBox."""

    currentIndexChanged = Signal(int)

    def __init__(self, items, chosen):
        """`items`: (title, about, code)."""
        super().__init__()
        self._codes = [code for *_, code in items]
        self._group = QButtonGroup(self)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for i, (title, about, _) in enumerate(items):
            card = Card(title, about)
            self._group.addButton(card, i)
            alone = i % 2 == 0 and i == len(items) - 1
            grid.addWidget(card, i // 2, i % 2, 1, 2 if alone else 1)
            grid.setColumnStretch(i % 2, 1)
        self._group.button(self.findData(chosen)).setChecked(True)
        self._group.idToggled.connect(lambda i, on: on and self.currentIndexChanged.emit(i))

    def findData(self, code) -> int:
        return self._codes.index(code)

    def setCurrentIndex(self, index: int) -> None:
        self._group.button(index).setChecked(True)

    def currentData(self):
        return self._codes[self._group.checkedId()]


def pressed_code(event) -> int:
    return event.nativeVirtualKey() if sys.platform == "win32" else code_of(event.nativeVirtualKey(), event.nativeScanCode())


class KeyButton(QPushButton):
    """Shows a shortcut key. After a click it takes the next keys pressed: Esc leaves them as they were, Delete removes them."""

    chosen = Signal(str)
    listening = Signal(bool)  # EchoSub's own keys must rest meanwhile, or they would act instead of arriving here
    refused = Signal()

    def __init__(self, keys: str, name: str):
        super().__init__(accessibleName=name)
        self._listens = False
        self.show_keys(keys)
        self.clicked.connect(self._listen)

    def show_keys(self, keys: str) -> None:
        self.keys = keys
        self._say(keys or tr("No key"))

    def _say(self, text: str) -> None:
        self.setText(text)
        self.setAccessibleDescription(text)  # screen readers say the name instead of the text

    def _listen(self) -> None:
        if not self._listens:
            self._listens = True
            self._say(tr("Press the keys…"))
            self.setFocus()
            self.listening.emit(True)

    def _end(self, keys: str | None) -> None:
        self._listens = False
        self.show_keys(self.keys if keys is None else keys)
        if keys is not None:
            self.chosen.emit(keys)
        self.listening.emit(False)

    def event(self, event) -> bool:
        if self._listens and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()  # or Alt with a letter would jump to a label
            return True
        if self._listens and event.type() == QEvent.Type.KeyPress:
            self.keyPressEvent(event)  # also Tab
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        if not self._listens:
            return super().keyPressEvent(event)
        key, held = event.key(), event.modifiers()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta) or event.isAutoRepeat():
            return
        ctrl, alt, shift = (bool(held & m) for m in (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.ShiftModifier))
        if key == Qt.Key.Key_Escape:
            self._end(None)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._end("")
        elif keys := written(ctrl, alt, shift, pressed_code(event)):  # the code is the same with a Hebrew keyboard
            self._end(keys)
        else:
            self.refused.emit()

    def focusOutEvent(self, event) -> None:
        if self._listens:
            self._end(None)
        super().focusOutEvent(event)


class CalmWheel(QObject):
    """Turning the wheel over a list or a number scrolls the page. It must not change a setting by accident."""

    def eventFilter(self, _watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()  # so that the page gets it
            return True
        return False

    def watch(self, page: QWidget) -> None:
        for kind in (QComboBox, QAbstractSpinBox):
            for w in page.findChildren(kind):
                w.installEventFilter(self)
                w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


def scrolling(page: QWidget) -> QScrollArea:
    area = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(page)
    return area
