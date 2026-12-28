"""Builds dist/EchoSub-<version>-setup.exe: EchoSub with its own Python and every library, so that installing needs nothing else.

Run it with Python 3.11 or newer on Windows, after `cargo build --release --locked` in `mirror`. Needs uv and Inno Setup 6.
It takes the base Python of the environment that uv makes, so it installs nothing on this PC.
"""

import argparse
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD, APP = ROOT / "build", ROOT / "build/app"
HELPER = "mirror/target/release/echosub_mirror.exe"
OWN = ("EchoSub.pyw", "LICENSE", "README.md", "extension", "src", HELPER)
# Parts of Python that EchoSub never uses
NO_PYTHON = ("site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "__pycache__", "_test*.pyd", "_ctypes_test.pyd",
             "_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "*.ico", "*.cat", "EXTERNALLY-MANAGED")
# Parts of Qt that EchoSub uses
QT = ("__init__.py", "_config.py", "_git_pyside_version.py", "*.abi3.dll", "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "Qt6Core.dll", "Qt6Gui.dll",
      "Qt6Widgets.dll", "msvcp140*.dll", "vcruntime140*.dll", "support", "plugins")
QT_PLUGINS = ("platforms/qwindows.dll", "platforms/qoffscreen.dll", "styles/*", "imageformats/qico.dll")
# Microsoft's runtime. Beside python.exe every library finds it, also on a new Windows that does not have it
RUNTIME = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcomp140.dll")


def libraries(offline: bool) -> tuple[Path, Path]:
    """The folder of the base Python, and that of the libraries in uv.lock, without NVIDIA's."""
    env = BUILD / "env"
    subprocess.run(["uv", "sync", "--python", "3.11", "--no-dev", "--locked", *(["--offline"] if offline else [])],
                   cwd=ROOT, env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env)}, check=True)
    base = subprocess.run([env / "Scripts/python.exe", "-c", "import sys; print(sys.base_prefix)"], capture_output=True, text=True, check=True)
    return Path(base.stdout.strip()), env / "Lib/site-packages"


def assemble(python: Path, packages: Path) -> None:
    if APP.exists():
        shutil.rmtree(APP)
    ignore = shutil.ignore_patterns(*NO_PYTHON)
    here = APP / "python"
    here.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python311.dll", "LICENSE.txt"):
        shutil.copy2(python / name, here)
    for name in ("DLLs", "Lib"):
        shutil.copytree(python / name, here / name, ignore=ignore)
    target = here / "Lib/site-packages"
    shutil.copytree(packages, target, ignore=shutil.ignore_patterns("__pycache__", "PySide6", "_virtualenv*"))
    qt = packages / "PySide6"
    for pattern in QT:
        for found in qt.glob(pattern):
            if found.name == "plugins":
                for plugin in (p for q in QT_PLUGINS for p in found.glob(q)):
                    to = target / "PySide6" / plugin.relative_to(qt)
                    to.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(plugin, to)
            elif found.is_dir():
                shutil.copytree(found, target / "PySide6" / found.name, ignore=ignore)
            else:
                (target / "PySide6").mkdir(exist_ok=True)
                shutil.copy2(found, target / "PySide6")
    for name in RUNTIME:
        shutil.copy2(qt / name, here)
    for name in OWN:
        (APP / name).parent.mkdir(parents=True, exist_ok=True)
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, APP / name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(ROOT / name, APP / name)
    shutil.copy2(ROOT / "installer/THIRD-PARTY.txt", APP)
    # Compiled now, so that the first start is quick and nothing is written into the program's folder later.
    # By the packaged Python itself: another version would write files that it ignores
    subprocess.run([here / "python.exe", "-I", "-B", "-m", "compileall", "-q", "-f", "-j", "0", "-s", APP, "--invalidation-mode", "unchecked-hash", APP], check=True)
    if strange := [f.name for f in APP.rglob("*.pyc") if not f.name.endswith(".cpython-311.pyc")]:
        raise SystemExit(f"Compiled by the wrong Python: {strange[:3]}")


def compiler() -> str:
    places = [Path(os.environ[v]) / p for v, p in (("ProgramFiles(x86)", "Inno Setup 6"), ("LOCALAPPDATA", "Programs/Inno Setup 6")) if v in os.environ]
    found = shutil.which("ISCC") or next((str(p / "ISCC.exe") for p in places if (p / "ISCC.exe").is_file()), None)
    if not found:
        raise SystemExit("Inno Setup 6 is needed: https://jrsoftware.org/isinfo.php")
    return found


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--offline", action="store_true", help="use only what uv has already downloaded")
    options.add_argument("--fast", action="store_true", help="pack quickly into a larger file, for tests")
    options = options.parse_args()
    if not (ROOT / HELPER).is_file():
        raise SystemExit("Build the window helper first: cargo build --release --locked, in the folder mirror")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assemble(*libraries(options.offline))
    files = [f for f in APP.rglob("*") if f.is_file()]
    print(f"{len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.0f} MB", flush=True)
    subprocess.run([compiler(), "/Qp", f"/DVersion={version}", *(["/DFast"] if options.fast else []), str(ROOT / "installer/echosub.iss")], check=True)
    made = ROOT / f"dist/EchoSub-{version}-setup.exe"
    print(f"{made.name}: {made.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
