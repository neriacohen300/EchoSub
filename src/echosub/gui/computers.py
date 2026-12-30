"""The part of the settings about two computers: letting others use this one, and using another one."""

import threading
from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..config import Settings
from ..far import identity
from ..far.together import Computers
from ..far.wire import PORT
from ..texts import tr
from ..transcribe.engine import EngineError
from .parts import Row, Tick


def side_by_side(*widgets: QWidget) -> QWidget:
    whole = QWidget()
    line = QHBoxLayout(whole)
    line.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        line.addWidget(w)
    return whole


class ComputersPart(QWidget):
    changed = Signal()  # the other computer is another one, so a running session has to start anew
    _tried = Signal(str, str)  # its name, or what is wrong

    def __init__(self, settings: Settings, save, computers: Computers, ready: Callable[[str | None], bool] = lambda heard: True):
        super().__init__()
        self._settings, self._save, self._computers, self._ready, self._trying = settings, save, computers, ready, False
        self.serve = Tick()
        self.code = QLineEdit(readOnly=True, minimumWidth=190, accessibleName=tr("Code of this computer"))
        copy, self.renew = QPushButton(tr("Copy")), QPushButton(tr("New code"))
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.code.text()))
        self.renew.setToolTip(tr("Computers that know the old code can then no longer use this one."))
        self.renew.clicked.connect(self._renew)
        self.state = QLabel(objectName="note", wordWrap=True)
        self.far_code = QLineEdit(identity.shown(identity.tidy(settings.far_code)), minimumWidth=190, maxLength=40, placeholderText="XXXX-XXXX-XXXX-XXXX")
        self.far_code.editingFinished.connect(self._code_typed)
        self.address = QLineEdit(settings.far_address, minimumWidth=190, maxLength=200, placeholderText=tr("Found by itself"))
        self.address.editingFinished.connect(self._address_typed)
        self.try_button = QPushButton(tr("Try"))
        self.try_button.clicked.connect(self.try_it)
        self.far_state = QLabel(objectName="note", wordWrap=True)
        self._tried.connect(self._show_tried)
        self.share = Tick(checked=settings.share)
        self.share.toggled.connect(self._share_changed)
        self.share_row = Row(tr("Show them the subtitles of this one"), self.share, tr("They can choose \"Another computer\" on the Home page, and then show the same subtitles at the same moment."))
        self.code_row = Row(tr("Code of this computer"), side_by_side(self.code, copy, self.renew))
        self.far_rows = (Row(tr("Code of the &other computer"), side_by_side(self.far_code, self.try_button)),
                         Row(tr("Its add&ress"), self.address, tr("Only needed if it is not found by itself: its name or number in the network, such as 192.168.1.20")), self.far_state)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        for part in (Row(tr("Let other computers &use this one"), self.serve, tr("EchoSub on another computer then sends its sound here and gets the words back. This computer needs the models.")),
                     self.share_row, self.code_row, self.state, *self.far_rows):
            box.addWidget(part)
        self.serve.setChecked(settings.serve)
        self.serve.toggled.connect(self._serve_changed)
        self._problem, self._watching = "", settings.mode == "watch"
        if settings.serve:
            self._problem = computers.serve(True)
            self.code.setText(computers.code())
        self.refresh()
        self._explain()

    def refresh(self) -> None:
        """Called often, because clients come and go."""
        on = self._settings.serve
        self.code_row.setVisible(on)
        self.share_row.setVisible(on)
        self.state.setVisible(on)
        watching = self._settings.mode == "watch"
        for part in self.far_rows:
            part.setVisible(self._settings.device == "far" or watching)
        if watching != self._watching:
            self._watching = watching
            self._explain()
        if on:
            names = ", ".join(self._computers.clients)
            text = self._problem or (tr("Connected: {names}", names=names) if names else tr(
                "Ready. On the other computer, choose \"Another computer\" under \"Run on\" and type this code. "
                "If a firewall asks, allow EchoSub in private networks; it uses port {port}.", port=PORT))
            if text != self.state.text():
                self.state.setText(text)

    def _serve_changed(self, on: bool) -> None:
        if on and not self._ready(None):  # the models are needed here
            self.serve.setChecked(False)
            return
        self._settings.serve = on
        self._problem = self._computers.serve(on)
        if on:
            self.code.setText(self._computers.code())
        self._save()
        self.refresh()

    def _renew(self) -> None:
        self._problem = self._computers.new_code()
        self.code.setText(self._computers.code())
        self.refresh()

    def _share_changed(self, on: bool) -> None:
        self._settings.share = on
        self._save()

    def _explain(self) -> None:
        self.far_state.setText(tr("The other computer sends the subtitles it shows, and hears nothing from here. The connection is encrypted and stays in your network.") if self._watching else tr("The other computer hears what plays here and sends the words back. The connection is encrypted and stays in your network."))

    def _code_typed(self) -> None:
        code = identity.tidy(self.far_code.text())
        if self.far_code.text().strip() and not code:
            self.far_state.setText(tr("This is not a whole code. It has 16 letters and numbers."))
            return
        self.far_code.setText(identity.shown(code))
        if code != self._settings.far_code:
            self._settings.far_code, self._settings.far_certificate = code, ""
            self._save()
            self._explain()
            self.changed.emit()

    def _address_typed(self) -> None:
        if (address := self.address.text().strip()) != self._settings.far_address:
            self._settings.far_address = address
            self._save()
            self.changed.emit()

    def try_it(self) -> None:
        if self._trying:
            return
        self._trying = True
        self.try_button.setEnabled(False)
        self.far_state.setText(tr("Looking for the other computer…"))
        threading.Thread(target=self._try, name="far", daemon=True).start()

    def _try(self) -> None:
        try:
            name, problem = self._computers.try_it(), ""
        except EngineError as e:
            name, problem = "", str(e)
        try:
            self._tried.emit(name, problem)
        except RuntimeError:
            pass  # the window is gone

    def _show_tried(self, name: str, problem: str) -> None:
        self._trying = False
        self.try_button.setEnabled(True)
        self.far_state.setText(problem or tr("Connected to {name}. Press Start on the Home page.", name=name))
