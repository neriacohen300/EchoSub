"""What a Linux desktop needs and Windows does not: which window system there is, and an entry in the menu of programs. For both: starting with the computer.
Must not import Qt."""

import os
import re
import shlex
import shutil
import sys
from pathlib import Path

ENTRY = "io.github.neriacohen300.EchoSub"  # name of the entry; the window says the same name, so that the desktop knows they belong together
ROOT = Path(__file__).resolve().parents[2]
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"  # also in installer/echosub.iss
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # where the Task Manager notes what the user switched off there


def wayland() -> bool:
    return sys.platform != "win32" and (os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))


def x11() -> bool:
    """Also true under Wayland as a rule: there XWayland runs programs made for X11."""
    return sys.platform != "win32" and bool(os.environ.get("DISPLAY"))


def prepare() -> None:
    """Before Qt starts. Under Wayland a window can neither choose its place nor stay above others, and subtitles need both. Through XWayland they can."""
    if wayland() and x11():
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")


def transparency() -> bool:
    """Whether windows can be partly transparent. Some X11 desktops show black instead."""
    if sys.platform == "win32" or wayland() or not x11():
        return True
    from .modes import x11 as window_system
    try:
        d = window_system.connect()
    except OSError:
        return True
    try:
        return bool(window_system.x.XGetSelectionOwner(d, window_system.x.XInternAtom(d, b"_NET_WM_CM_S0", 0)))
    finally:
        window_system.x.XCloseDisplay(d)


def bring_forward(window: int) -> None:
    """A window of ours under X11, also when it is minimized. Desktops ignore a program that wants this for itself, if something else was used since; what looks like
    the click on a taskbar is obeyed. Only when the user asked for the window."""
    from .modes import x11 as window_system
    try:
        d = window_system.connect()
    except OSError:
        return
    window_system.activate(d, window)
    window_system.x.XCloseDisplay(d)


def program() -> list[str]:
    """What starts this EchoSub: the AppImage, or the source with this Python."""
    image = os.environ.get("APPIMAGE")
    return [image] if image else [sys.executable, str(ROOT / "EchoSub.pyw")]


def extension() -> Path:
    """The folder of the browser extension. Within an AppImage its place changes with every start, and some browsers may not look into hidden folders,
    so there it is copied into the user's own folder. Raises OSError."""
    own = ROOT / "extension"
    if not os.environ.get("APPIMAGE"):
        return own
    copy = Path.home() / "EchoSub" / "extension"
    if not (copy / "manifest.json").is_file() or (copy / "manifest.json").read_bytes() != (own / "manifest.json").read_bytes():
        shutil.copytree(own, copy, dirs_exist_ok=True)
    return copy


def command(*words: str) -> str:
    return shlex.join([*program(), *words])


def _data() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def entry() -> Path:
    return _data() / "applications" / f"{ENTRY}.desktop"


def _quoted(word: str) -> str:
    """As the rules for such files want it, which are not those of a shell."""
    for c in '\\"`$':
        word = word.replace(c, "\\" + c)
    return f'"{word}"'.replace("\\", "\\\\").replace("%", "%%")


def _autostart() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / f"{ENTRY}.desktop"


def starts_with_computer() -> bool:
    if sys.platform != "win32":
        return _autostart().is_file()
    import winreg

    def value(key: str):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                return winreg.QueryValueEx(k, "EchoSub")[0]
        except FileNotFoundError:
            return None

    return bool(value(RUN)) and not (value(APPROVED) or b"\2")[0] & 1


def start_with_computer(on: bool) -> None:
    """When this user signs in, with the window minimized. Raises OSError."""
    if sys.platform != "win32":
        if not on:
            return _autostart().unlink(missing_ok=True)
        _autostart().parent.mkdir(parents=True, exist_ok=True)
        _autostart().write_text(f"[Desktop Entry]\nType=Application\nName=EchoSub\nExec={' '.join(map(_quoted, program()))} --minimized\nIcon={ENTRY}\nTerminal=false\n",
                                encoding="utf-8")
        return
    import winreg

    python = Path(sys.executable).with_name("pythonw.exe")  # without a black window
    command = f'"{python if python.is_file() else sys.executable}" -I "{ROOT / "EchoSub.pyw"}" --minimized'
    for key in (APPROVED, RUN):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, "EchoSub")
        except FileNotFoundError:
            pass
    if on:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.SetValueEx(k, "EchoSub", 0, winreg.REG_SZ, command)


def add_to_menu() -> None:
    """Also corrects an entry whose program was moved. Raises OSError."""
    icon = _data() / "icons/hicolor/256x256/apps" / f"{ENTRY}.png"
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).parent / "gui/echosub.png", icon)
    entry().parent.mkdir(parents=True, exist_ok=True)
    entry().write_text(f"""[Desktop Entry]
Type=Application
Name=EchoSub
Comment=Subtitles and translation for whatever plays on this computer
Comment[he]=כתוביות ותרגום לכל מה שמתנגן במחשב
Exec={" ".join(map(_quoted, program()))}
Icon={ENTRY}
Categories=AudioVideo;Audio;Video;
StartupWMClass=EchoSub
Terminal=false
""", encoding="utf-8")


def remove_from_menu() -> None:
    entry().unlink(missing_ok=True)
    (_data() / "icons/hicolor/256x256/apps" / f"{ENTRY}.png").unlink(missing_ok=True)


def in_menu() -> bool:
    return entry().is_file()


def _named_in(file: Path) -> str:
    """The program that such a file starts."""
    line = re.search(r'^Exec="((?:[^"\\]|\\.)*)"', file.read_text(encoding="utf-8").replace("\\\\", "\\"), re.MULTILINE)
    return re.sub(r"\\(.)", r"\1", line[1]).replace("%%", "%") if line else ""


def follow() -> None:
    """An AppImage is one file that people move, say out of their downloads. What was written about its old place is written again. While something is still
    at the old place, that stays the one that is started. Raises OSError."""
    if sys.platform == "win32" or not os.environ.get("APPIMAGE"):
        return
    for file, write in ((entry(), add_to_menu), (_autostart(), lambda: start_with_computer(True))):
        if file.is_file() and (old := _named_in(file)) and not Path(old).exists():
            write()
