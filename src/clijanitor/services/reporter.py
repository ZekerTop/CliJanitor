from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

from ..models import SessionRecord
from .deleter import DeleteOutcome


def append_delete_log(
    log_file: Path,
    selected: list[SessionRecord],
    outcome: DeleteOutcome,
    purge: bool,
    dry_run: bool,
) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "mode": "purge" if purge else "trash",
        "dry_run": dry_run,
        "requested_count": outcome.requested_count,
        "deleted_count": len(outcome.deleted),
        "failed_count": len(outcome.failed),
        "selected_ids": [item.id for item in selected],
        "deleted_ids": [item.id for item in outcome.deleted],
        "failed": [{"id": item.id, "error": error} for item, error in outcome.failed],
    }

    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
