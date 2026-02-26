from datetime import datetime, timezone
from pathlib import Path

from clijanitor.models import ProviderName, SessionRecord
from clijanitor.services.filter import filter_sessions


def _session(session_id: str, title: str, ts: str) -> SessionRecord:
    return SessionRecord(
        id=session_id,
        provider=ProviderName.CODEX,
        path=Path(f"/tmp/{session_id}.jsonl"),
        root=Path("/tmp"),
        title=title,
        size_bytes=123,
        modified_at=datetime.fromisoformat(ts).astimezone(timezone.utc),
    )


def test_filter_keyword_and_before_date() -> None:
    sessions = [
        _session("a1", "deploy bug", "2026-01-10T10:00:00+00:00"),
        _session("a2", "release note", "2026-02-10T10:00:00+00:00"),
    ]

    filtered = filter_sessions(
        sessions,
        keyword="deploy",
        before=datetime(2026, 2, 1, tzinfo=timezone.utc).date(),
    )

    assert len(filtered) == 1
    assert filtered[0].id == "a1"
