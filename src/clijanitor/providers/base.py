from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class ProviderDefaults:
    roots: list[Path]
    include_globs: list[str]
    exclude_globs: list[str] = field(default_factory=lambda: ["**/.git/**", "**/node_modules/**"])
    max_files: int = 5000
