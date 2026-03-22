from __future__ import annotations

from datetime import date

from ..models import ArchiveScope, ProviderName, SessionRecord


def filter_sessions(
    sessions: list[SessionRecord],
    providers: set[ProviderName] | None = None,
    keyword: str | None = None,
    before: date | None = None,
    after: date | None = None,
    min_size: int | None = None,
    max_size: int | None = None,
    archive_scope: ArchiveScope = ArchiveScope.ACTIVE,
) -> list[SessionRecord]:
    keyword_norm = keyword.lower().strip() if keyword else None

    filtered: list[SessionRecord] = []
    for session in sessions:
        if providers and session.provider not in providers:
            continue
        if archive_scope == ArchiveScope.ACTIVE and session.is_archived:
            continue
        if archive_scope == ArchiveScope.ARCHIVED and not session.is_archived:
            continue

        if keyword_norm:
            haystack = f"{session.title} {session.path}".lower()
            if keyword_norm not in haystack:
                continue

        session_date = session.modified_at.date()
        if before and session_date >= before:
            continue
        if after and session_date <= after:
            continue

        if min_size is not None and session.size_bytes < min_size:
            continue
        if max_size is not None and session.size_bytes > max_size:
            continue

        filtered.append(session)

    return filtered
