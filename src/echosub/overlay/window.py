"""Transparent, always on top, and clicks pass through it unless the user is moving it."""

import math
import sys
import unicodedata
from dataclasses import replace

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QRegion, QTextLayout, QTextOption
from PySide6.QtWidgets import QWidget

from .. import desktop
from ..config import Settings
from ..languages import RIGHT_TO_LEFT
from ..subtitles.model import Cue
from ..texts import LANGUAGE, tr

HIDE_AFTER = 2000  # ms without text. A window that comes back shows its old picture for a moment, so it is emptied first and hidden later
NOTICE = 1500  # ms that a message of EchoSub itself stays
GAP = 0.15  # between two boxes, of the size of the letters
ORIGINAL = 0.65  # size of the original above its translation
TV_EXAMPLE = Cue(-1, 0, 0, tr("- Are you coming with us?\n- Yes, in a minute."), LANGUAGE)
EXAMPLE = Cue(-1, 0, 0, "כך ייראו הכתוביות", "he", "This is what subtitles will look like")
SAMPLE = [Cue(-2, 0, 0, "Drag me where you want subtitles", "en"), Cue(-1, 0, 0, "גררו אותי למקום הרצוי", "he")]
FLAGS = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
if sys.platform != "win32":  # most Linux desktops keep the full-screen window in use above all that is "always on top", but not above windows they do not manage
    FLAGS |= Qt.WindowType.BypassWindowManagerHint


def is_right_to_left(text: str) -> bool:
    """By the first letter that has a direction."""
    return next((unicodedata.bidirectional(c) != "L" for c in text if unicodedata.bidirectional(c) in ("L", "R", "AL")), False)


def layout_text(cue: Cue, font: QFont, width: float) -> tuple[QTextLayout, float, float]:
    """The laid out text with its real width and height. The cue's language sets the direction; Qt orders mixed text."""
    option = QTextOption(Qt.AlignmentFlag.AlignHCenter)
    option.setTextDirection(Qt.LayoutDirection.RightToLeft if cue.language in RIGHT_TO_LEFT else Qt.LayoutDirection.LeftToRight)
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout = QTextLayout(cue.text.replace("\n", "\u2028"), font)
    layout.setTextOption(option)
    layout.beginLayout()
    height = widest = 0.0
    while (line := layout.createLine()).isValid():
        line.setLineWidth(width)
        line.setPosition(QPointF(0, height))
        height += line.height()
        widest = max(widest, line.naturalTextWidth())
    layout.endLayout()
    return layout, widest, height


_letters_known = False


def know_all_letters() -> None:
    """For the first letter that the subtitle font does not have (a note, Chinese), Qt opens every font of the computer, once for symbols and once for East Asia.
    With 700 fonts the whole program stood still for up to a second, sound included. So it happens before a session, not in the middle of a film."""
    global _letters_known
    if _letters_known:
        return
    _letters_known = True
    picture = QImage(64, 64, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(picture)
    for text in ("\u266a", "\u4f60\u597d"):
        layout_text(Cue(-1, 0, 0, text, "en"), QFont("Segoe UI", 12), 1e6)[0].draw(painter, QPointF(0, 0))
    painter.end()


class SubtitleWindow(QWidget):
    moved = Signal()  # the user put it somewhere else; the settings already hold the new place

    def __init__(self, settings: Settings):
        super().__init__(None, FLAGS | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(tr("EchoSub subtitles"))
        self._settings, self._lines, self._moving = settings, [], False
        self._preview = False
        self.hidden = False  # by the user, while a session goes on
        self._notice: Cue | None = None
        self._notice_timer = QTimer(self, interval=NOTICE, singleShot=True)
        self._notice_timer.timeout.connect(self._end_notice)
        self._grabbed: QPoint | None = None
        self._transparent, self._boxes, self._shape = True, QRegion(), QRegion()
        self._hide_timer = QTimer(self, interval=HIDE_AFTER, singleShot=True)
        self._hide_timer.timeout.connect(self.hide)
        self.place()

    def place(self) -> None:
        """Apply the saved place and text size. Falls back to the main screen if the saved one is gone."""
        screens = QGuiApplication.screens()
        screen = next((s for s in screens if s.name() == self._settings.screen), QGuiApplication.primaryScreen())
        area = screen.geometry()
        self._font = QFont(self._settings.font, self._settings.font_size, QFont.Weight.DemiBold if self._settings.bold else QFont.Weight.Normal)
        _, _, line = layout_text(SAMPLE[1], self._font, 1e6)
        width, height = int(area.width() * self._settings.width / 100), int(min(area.height(), line * (7 if self._settings.show_original else 4.5)))
        self._area = area
        self.setGeometry(int(area.x() + area.width() * self._settings.x - width / 2),
                         int(area.y() + area.height() * self._settings.y - height), width, height)
        self._make_room()
        self.update()

    def _make_room(self) -> None:
        """Long subtitles on a small screen, or in large letters, may need more than the usual height. The window then grows upwards, and at the top of the
        screen downwards. It stays so until `place`, because subtitles that change their place again and again are hard to read."""
        g, area = self.geometry(), self._area
        needed = min(area.height(), math.ceil(sum(self._height(c) for c in self._visible_lines())))
        if needed > g.bottom() + 1 - max(g.top(), area.top()):
            self.setGeometry(g.x(), max(area.top(), g.bottom() + 1 - needed), g.width(), needed)

    def _small(self) -> QFont:
        small = QFont(self._font)
        small.setPointSizeF(self._font.pointSizeF() * ORIGINAL)
        return small

    def _parts(self, cue: Cue) -> list[tuple[Cue, QFont]]:
        """What is drawn for one cue, the lowest first."""
        parts = [(cue, self._font)]
        if cue.original and self._settings.show_original:
            parts.append((replace(cue, text=cue.original, language="he" if is_right_to_left(cue.original) else "en"), self._small()))
        return parts

    def _height(self, cue: Cue) -> float:
        """With the gap above it."""
        return sum(height + size * GAP for _, _, height, size, _ in (self._lay_out(*part) for part in self._parts(cue)))

    def set_lines(self, lines: list[Cue]) -> None:
        if lines == self._lines:
            return
        self._lines = lines
        self._make_room()
        self._show_or_hide()
        self.raise_()  # above anything else that is always on top, such as a small video window
        self.update()

    def set_moving(self, moving: bool) -> None:
        self._moving = moving
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, not moving)  # this hides the window
        self.setCursor(Qt.CursorShape.SizeAllCursor if moving else Qt.CursorShape.ArrowCursor)
        self._show_or_hide()
        self.update()

    def set_preview(self, on: bool) -> None:
        """Shows an example while nothing is being said, so that a design can be judged."""
        self._preview = on
        self._show_or_hide()
        self.update()

    def set_hidden(self, hidden: bool) -> None:
        self.hidden = hidden
        self._show_or_hide()
        self.update()

    def say(self, text: str) -> None:
        """A short message about EchoSub itself, seen only if there is no subtitle in its place."""
        self._notice = Cue(-1, 0, 0, text, LANGUAGE)
        self._notice_timer.start()
        self._show_or_hide()
        self.raise_()
        self.update()

    def _end_notice(self) -> None:
        self._notice = None
        self._show_or_hide()
        self.update()

    def _visible_lines(self) -> list[Cue]:
        return [] if self.hidden else self._lines

    def _show_or_hide(self) -> None:
        wanted = bool(self._visible_lines()) or self._notice is not None or self._moving or self._preview
        if wanted:
            self._hide_timer.stop()
            if not self.isVisible():
                self.show()
                self.raise_()
        elif self.isVisible() and not self._hide_timer.isActive():
            self._hide_timer.start()

    def showEvent(self, event) -> None:
        self._transparent = desktop.transparency()  # it can be switched on and off
        super().showEvent(event)

    def _cut(self, shape: QRegion) -> None:
        """Where nothing can be transparent, the window gets the shape of the subtitles. An empty shape is the whole window."""
        if shape != self._shape:
            self._shape = shape
            self.setMask(shape)
            self.update()  # what lay outside of the last shape was not painted

    def paintEvent(self, _event) -> None:
        self._boxes = QRegion()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        if self._moving:  # nearly invisible, but it lets the mouse catch the whole window
            p.setPen(QColor(255, 255, 255, 200))
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        s, bottom = self._settings, float(self.height())
        p.setOpacity(s.opacity / 100)
        example = SAMPLE if self._moving else [TV_EXAMPLE if s.tv_captions else EXAMPLE] if self._preview else []
        for cue in reversed(self._visible_lines() or example or ([self._notice] if self._notice else [])):
            if bottom < self.height() and self._height(cue) > bottom + 1:
                break  # even the whole screen has no room for the older one, and half a line is worse than none
            for part in self._parts(cue):
                if part[0] is cue or self._lay_out(*part)[2] <= bottom + 1:
                    bottom = self._draw(p, *part, bottom)
        shape = QRegion() if self._transparent or self._moving else self._boxes if not self._boxes.isEmpty() else QRegion(0, 0, 1, 1)
        if shape != self._shape:
            QTimer.singleShot(0, self, lambda: self._cut(shape))  # not while it is being painted

    def _lay_out(self, cue: Cue, font: QFont) -> tuple[QTextLayout, float, float, float, float]:
        """The text with its real width and height, the size of its letters, and the room left and right of it."""
        size = font.pointSizeF()
        if self._settings.tv_captions:  # its lines must not wrap, so letters that are too large for the window get smaller
            _, widest, _ = layout_text(cue, font, 1e6)
            if widest > (room := (self.width() - size) * 0.99):
                font = QFont(font)
                font.setPointSizeF(size := size * room / widest)
        side = size * 0.5
        return *layout_text(cue, font, self.width() - 2 * side), size, side

    def _draw(self, p: QPainter, cue: Cue, font: QFont, bottom: float) -> float:
        """One cue in its box, standing on `bottom`. Returns where the next one above it stands."""
        s = self._settings
        layout, width, height, size, side = self._lay_out(cue, font)
        top, edge = bottom - height, max(1.0, size / 16)
        box = QColor(s.box_color)
        box.setAlphaF(s.box_opacity / 100)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(box)
        around = QPainterPath()
        around.addRoundedRect(QRectF((self.width() - width) / 2 - side, top, width + 2 * side, height), side / 2, side / 2)
        p.drawPath(around)
        self._boxes += QRegion(around.toFillPolygon().toPolygon())
        text = QColor(s.text_color)
        behind = QColor(0, 0, 0, 230) if text.lightnessF() > 0.35 else QColor(255, 255, 255, 230)
        p.setPen(behind)
        if s.edge == "outline":
            for dx in (-edge, 0, edge):
                for dy in (-edge, 0, edge):
                    if dx or dy:
                        layout.draw(p, QPointF(side + dx, top + dy))
        elif s.edge == "shadow":
            for step in (1.0, 1.6, 2.2):
                p.setPen(QColor(behind.red(), behind.green(), behind.blue(), int(200 / step)))
                layout.draw(p, QPointF(side + edge * step, top + edge * step))
        p.setPen(text)
        layout.draw(p, QPointF(side, top))
        return top - size * GAP

    def mousePressEvent(self, event) -> None:
        if self._moving and event.button() == Qt.MouseButton.LeftButton:
            self._grabbed = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._grabbed is not None:
            self.move(event.globalPosition().toPoint() - self._grabbed)

    def mouseReleaseEvent(self, _event) -> None:
        if self._grabbed is None:
            return
        self._grabbed = None
        self.remember_place()

    def remember_place(self) -> None:
        g = self.geometry()
        screen = QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()
        area, s = screen.geometry(), self._settings
        s.screen = screen.name()
        s.x = min(1.0, max(0.0, (g.x() + g.width() / 2 - area.x()) / area.width()))
        s.y = min(1.0, max(0.05, (g.y() + g.height() - area.y()) / area.height()))
        self.place()
        self.moved.emit()
