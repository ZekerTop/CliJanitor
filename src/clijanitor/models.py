from __future__ import annotations

from datetime import datetime
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class ProviderName(str, Enum):
    CLAUDE_CODE = "claude_code"
    CODEX = "codex"
    GEMINI = "gemini"


class ArchiveScope(str, Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    ALL = "all"


class SessionRecord(BaseModel):
    id: str
    provider: ProviderName
    path: Path
    root: Path
    title: str
    size_bytes: int = Field(ge=0)
    modified_at: datetime
    is_archived: bool = False

    def to_json_dict(self) -> dict[str, str | int | bool]:
        return {
            "id": self.id,
            "provider": self.provider.value,
            "path": str(self.path),
            "root": str(self.root),
            "title": self.title,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at.isoformat(),
            "is_archived": self.is_archived,
        }
