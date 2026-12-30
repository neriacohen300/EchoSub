"""Builds dist/EchoSub-<version>-x86_64.AppImage: one file that runs on most Linux desktops, with its own Python and every library.

Run it with Python 3.11 or newer on Linux (x86-64). Needs uv, mksquashfs (squashfs-tools) and patchelf, and the libraries of LIBS on this computer.
It takes the base Python of the environment that uv makes. The computer it runs on must have glibc 2.34 or newer, which Qt asks for.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD, APP = ROOT / "build", ROOT / "build/EchoSub.AppDir"
ENTRY = "io.github.neriacohen300.EchoSub"  # as in desktop.py
OWN = ("EchoSub.pyw", "LICENSE", "README.md", "extension", "src")
# The small program that begins every AppImage and shows its contents as a folder
STARTER = "https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
STARTER_SHA256 = "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"
NO_PYTHON = ("site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "__pycache__", "_test*.so", "_ctypes_test*.so", "_tkinter*.so",
             "config-3.11-*", "EXTERNALLY-MANAGED", "*.a", "pkgconfig", "tcl*", "tk*", "itcl*", "thread[0-9]*", "libtcl*", "libtk*", "terminfo")
# Parts of Qt that EchoSub uses
QT = ("__init__.py", "_config.py", "_git_pyside_version.py", "libpyside6.abi3.so*", "QtCore.abi3.so", "QtGui.abi3.so", "QtWidgets.abi3.so", "support",
      *(f"Qt/lib/libQt6{n}.so.6" for n in ("Core", "Gui", "Widgets", "DBus", "XcbQpa", "OpenGL")), "Qt/lib/libicu*", "Qt/plugins/platforms/libqxcb.so", "Qt/plugins/platforms/libqoffscreen.so",
      "Qt/plugins/imageformats/libqico.so", "Qt/plugins/platformthemes/libqxdgdesktopportal.so", "Qt/plugins/platforminputcontexts/*")
# Needed by Qt, and missing on some desktops. Taken from this computer
LIBS = ("libxcb-cursor.so.0", "libxcb-icccm.so.4", "libxcb-image.so.0", "libxcb-keysyms.so.1", "libxcb-randr.so.0", "libxcb-render-util.so.0", "libxcb-render.so.0", "libxcb-shape.so.0",
        "libxcb-shm.so.0", "libxcb-sync.so.1", "libxcb-util.so.1", "libxcb-xfixes.so.0", "libxcb-xkb.so.1", "libxkbcommon-x11.so.0", "libxkbcommon.so.0", "libgthread-2.0.so.0")
RUN = """#!/bin/sh
# -I: the user's own Python packages and settings do not get in. -B: nothing is written
here="$(dirname "$(readlink -f "$0")")"
exec "$here/python/bin/python3.11" -I -B "$here/EchoSub.pyw" "$@"
"""


def libraries(offline: bool) -> tuple[Path, Path]:
    """The folder of the base Python, and that of the libraries in uv.lock, without NVIDIA's."""
    env = BUILD / "env-linux"
    subprocess.run(["uv", "sync", "--python", "3.11", "--managed-python", "--no-dev", "--locked", *(["--offline"] if offline else [])],
                   cwd=ROOT, env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env)}, check=True)
    base = subprocess.run([env / "bin/python", "-c", "import sys; print(sys.base_prefix)"], capture_output=True, text=True, check=True)
    return Path(base.stdout.strip()), env / "lib/python3.11/site-packages"


def assemble(python: Path, packages: Path) -> None:
    if APP.exists():
        shutil.rmtree(APP)
    ignore = shutil.ignore_patterns(*NO_PYTHON)
    here = APP / "python"
    (here / "bin").mkdir(parents=True)
    shutil.copy2(python / "bin/python3.11", here / "bin")
    shutil.copytree(python / "lib", here / "lib", ignore=ignore, symlinks=True)
    target = here / "lib/python3.11/site-packages"
    shutil.copytree(packages, target, ignore=shutil.ignore_patterns("__pycache__", "PySide6", "_virtualenv*"))
    qt = packages / "PySide6"
    for pattern in QT:
        found = list(qt.glob(pattern))
        if not found:
            raise SystemExit(f"Qt has no {pattern}")
        for part in found:
            to = target / "PySide6" / part.relative_to(qt)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(part, to, ignore=ignore) if part.is_dir() else shutil.copy2(part, to)
    known = {line.split()[0]: line.split()[-1] for line in subprocess.run(["/sbin/ldconfig", "-p"], capture_output=True, text=True, check=True).stdout.splitlines()
             if "x86-64" in line}
    for name in LIBS:
        if name not in known:
            raise SystemExit(f"{name} is needed on this computer")
        to = target / "PySide6/Qt/lib" / name
        shutil.copy2(Path(known[name]).resolve(), to)
        subprocess.run(["patchelf", "--force-rpath", "--set-rpath", "$ORIGIN", to], check=True)
    for name in OWN:
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, APP / name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(ROOT / name, APP / name)
    shutil.copy2(ROOT / "installer/THIRD-PARTY.txt", APP)
    (APP / "AppRun").write_text(RUN)
    (APP / "AppRun").chmod(0o755)
    (APP / f"{ENTRY}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName=EchoSub\nExec=AppRun\nIcon={ENTRY}\nCategories=AudioVideo;Audio;Video;\nStartupWMClass={ENTRY}\n")
    shutil.copy2(ROOT / "src/echosub/gui/echosub.png", APP / f"{ENTRY}.png")
    (APP / ".DirIcon").symlink_to(f"{ENTRY}.png")
    # Compiled now, because nothing can be written into the file later
    subprocess.run([here / "bin/python3.11", "-I", "-B", "-m", "compileall", "-q", "-f", "-j", "0", "-s", APP, "--invalidation-mode", "unchecked-hash", APP], check=True)


def pack(made: Path, quick: bool) -> None:
    starter = BUILD / "runtime-x86_64"
    if not starter.is_file():
        urllib.request.urlretrieve(STARTER, starter)
    if hashlib.sha256(starter.read_bytes()).hexdigest() != STARTER_SHA256:
        starter.unlink()
        raise SystemExit("The AppImage starter is not the expected one")
    contents = BUILD / "contents.squashfs"
    contents.unlink(missing_ok=True)
    subprocess.run(["mksquashfs", APP, contents, "-root-owned", "-noappend", "-quiet", "-no-progress", "-comp", "zstd", "-Xcompression-level", "3" if quick else "19"], check=True)
    made.parent.mkdir(exist_ok=True)
    with made.open("wb") as out:
        for part in (starter, contents):
            with part.open("rb") as f:
                shutil.copyfileobj(f, out)
    made.chmod(0o755)
    contents.unlink()


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--offline", action="store_true", help="use only what uv has already downloaded")
    options.add_argument("--fast", action="store_true", help="pack quickly into a larger file, for tests")
    options = options.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assemble(*libraries(options.offline))
    files = [f for f in APP.rglob("*") if f.is_file()]
    print(f"{len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.0f} MB", flush=True)
    made = ROOT / f"dist/EchoSub-{version}-x86_64.AppImage"
    pack(made, options.fast)
    print(f"{made.name}: {made.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
