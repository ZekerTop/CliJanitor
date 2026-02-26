from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil

from send2trash import send2trash

from ..models import SessionRecord


@dataclass(slots=True)
class DeleteOutcome:
    requested_count: int = 0
    deleted: list[SessionRecord] = field(default_factory=list)
    failed: list[tuple[SessionRecord, str]] = field(default_factory=list)


def _purge_path(path: Path) -> None:
    if path.is_file() or path.is_symlink():
        path.unlink(missing_ok=False)
        return
    if path.is_dir():
        shutil.rmtree(path)
        return
    raise FileNotFoundError(f"Path does not exist: {path}")


def _safe_delete(path: Path, purge: bool) -> None:
    if purge:
        _purge_path(path)
    else:
        send2trash(str(path))


def delete_sessions(sessions: list[SessionRecord], purge: bool = False, dry_run: bool = False) -> DeleteOutcome:
    outcome = DeleteOutcome(requested_count=len(sessions))

    for session in sessions:
        if dry_run:
            outcome.deleted.append(session)
            continue

        try:
            _safe_delete(session.path, purge=purge)
        except Exception as exc:  # noqa: BLE001
            outcome.failed.append((session, str(exc)))
            continue

        outcome.deleted.append(session)

    return outcome
