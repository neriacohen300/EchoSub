"""Output devices the user can choose from."""

import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass

if sys.platform == "win32":
    import capture_system_or_process_audio as cspa
else:
    from . import pulse as cspa

from ..texts import tr

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutputDevice:
    id: str
    name: str
    is_default: bool


def list_outputs() -> list[OutputDevice]:
    default = cspa.default_output_device_id()
    return [OutputDevice(d.device_id, d.name or tr("Unknown output"), d.device_id == default) for d in cspa.output_devices()]


class DeviceWatcher:
    """Calls `changed(devices)` from its own thread when an output appears, disappears or becomes the default. `devices` are those seen last."""

    def __init__(self, changed: Callable[[list[OutputDevice]], None], interval: float = 2.0):
        self._changed, self._interval = changed, interval
        self.devices: list[OutputDevice] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="audio-devices", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def _run(self) -> None:
        known = None
        while not self._stop.is_set():
            try:
                devices = list_outputs()
            except (RuntimeError, OSError) as e:  # Windows can refuse while a device is being removed; try again
                log.warning("listing outputs failed: %s", e)
            else:
                if known is not None and devices != known:
                    self._changed(devices)
                known = self.devices = devices
            self._stop.wait(self._interval)
