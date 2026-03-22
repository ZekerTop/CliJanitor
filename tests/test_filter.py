from datetime import datetime, timezone
from pathlib import Path

from clijanitor.models import ArchiveScope, ProviderName, SessionRecord
from clijanitor.services.filter import filter_sessions


def _session(session_id: str, title: str, ts: str, *, is_archived: bool = False) -> SessionRecord:
    return SessionRecord(
        id=session_id,
        provider=ProviderName.CODEX,
        path=Path(f"/tmp/{session_id}.jsonl"),
        root=Path("/tmp"),
        title=title,
        size_bytes=123,
        modified_at=datetime.fromisoformat(ts).astimezone(timezone.utc),
        is_archived=is_archived,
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


def test_filter_archive_scope_defaults_to_active_only() -> None:
    sessions = [
        _session("active-1", "keep me", "2026-01-10T10:00:00+00:00"),
        _session("arch-1", "history", "2026-01-10T10:00:00+00:00", is_archived=True),
    ]

    filtered = filter_sessions(sessions)

    assert [item.id for item in filtered] == ["active-1"]


def test_filter_archive_scope_can_target_archived_or_all() -> None:
    sessions = [
        _session("active-1", "keep me", "2026-01-10T10:00:00+00:00"),
        _session("arch-1", "history", "2026-01-10T10:00:00+00:00", is_archived=True),
    ]

    archived_only = filter_sessions(sessions, archive_scope=ArchiveScope.ARCHIVED)
    all_sessions = filter_sessions(sessions, archive_scope=ArchiveScope.ALL)

    assert [item.id for item in archived_only] == ["arch-1"]
    assert [item.id for item in all_sessions] == ["active-1", "arch-1"]
