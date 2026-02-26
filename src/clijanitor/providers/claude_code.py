from __future__ import annotations

import os
from pathlib import Path

from .base import ProviderDefaults


def defaults() -> ProviderDefaults:
    home = Path.home()
    appdata = Path(os.getenv("APPDATA", ""))

    roots = [
        home / ".claude" / "projects",
        home / ".config" / "claude" / "projects",
    ]
    if appdata.as_posix() != ".":
        roots.append(appdata / "Claude" / "projects")

    return ProviderDefaults(
        roots=roots,
        include_globs=["**/*.jsonl", "**/*.json"],
        max_files=6000,
    )
