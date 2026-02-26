from __future__ import annotations

from pathlib import Path

from cx_Freeze import Executable, setup

import clijanitor
import flet_desktop

ROOT = Path(__file__).resolve().parent
ICON_PATH = ROOT / "assets" / "clijanitor.ico"

flet_desktop_dir = Path(flet_desktop.__file__).resolve().parent

# flet_desktop contains the Flutter runtime under app/.
include_files = [
    (str(flet_desktop_dir / "app"), "flet_desktop/app"),
    (str(ICON_PATH), "clijanitor.ico"),
]

build_exe_options = {
    "packages": [
        "clijanitor",
        "flet",
        "flet_desktop",
        "send2trash",
        "pydantic",
        "tomli_w",
    ],
    "include_files": include_files,
    "include_msvcr": True,
}

executables = [
    Executable(
        script=str(ROOT / "src" / "clijanitor" / "gui.py"),
        base="Win32GUI",
        target_name="CliJanitor.exe",
        icon=str(ICON_PATH),
    )
]

setup(
    name="CliJanitor",
    version=clijanitor.__version__,
    description="CliJanitor Desktop",
    options={"build_exe": build_exe_options},
    executables=executables,
)
