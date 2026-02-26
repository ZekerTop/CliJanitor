from __future__ import annotations

from pathlib import Path

from .base import ProviderDefaults


def defaults() -> ProviderDefaults:
    home = Path.home()

    return ProviderDefaults(
        roots=[
            home / ".gemini" / "history",
            home / ".gemini" / "sessions",
            home / ".gemini" / "tmp",
            home / ".config" / "gemini" / "history",
            home / ".config" / "gemini" / "tmp",
        ],
        include_globs=[
            "**/chats/session-*.json",
            "**/chats/session-*.jsonl",
            "**/chats/session-*.md",
            "**/chats/session-*.txt",
            "**/*.json",
            "**/*.jsonl",
            "**/*.md",
            "**/*.txt",
        ],
        exclude_globs=[
            "**/.git/**",
            "**/node_modules/**",
            "**/bin/**",
            "**/logs.json",
            "**/logs.json.invalid_json.*",
        ],
        max_files=6000,
    )
