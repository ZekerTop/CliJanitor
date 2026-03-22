from __future__ import annotations

from pathlib import Path

from .base import ProviderDefaults


def defaults() -> ProviderDefaults:
    home = Path.home()

    return ProviderDefaults(
        roots=[
            home / ".codex" / "sessions",
            home / ".codex" / "archived_sessions",
            home / ".codex" / "history",
            home / ".config" / "codex" / "sessions",
        ],
        include_globs=["**/*.jsonl", "**/*.json", "**/*.md"],
        max_files=6000,
    )
