from __future__ import annotations

from pathlib import Path


def is_file_readable(path: Path) -> bool:
    return path.exists() and path.is_file()
