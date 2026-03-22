from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path, PurePosixPath

from ..config import AppConfig
from ..models import ProviderName, SessionRecord
from ..utils.paths import relative_or_absolute


@dataclass(slots=True)
class ScanStats:
    scanned_roots: int = 0
    existing_roots: int = 0
    scanned_files: int = 0
    skipped_errors: int = 0


def _session_id(provider: ProviderName, path: Path) -> str:
    raw = f"{provider.value}|{path.as_posix().lower()}"
    return hashlib.blake2b(raw.encode("utf-8"), digest_size=8).hexdigest()


def _matches_glob(path: Path, root: Path, pattern: str) -> bool:
    relative = path.relative_to(root).as_posix()
    return PurePosixPath(relative).match(pattern)


def _is_excluded(path: Path, root: Path, exclude_globs: list[str]) -> bool:
    if not exclude_globs:
        return False
    for pattern in exclude_globs:
        if _matches_glob(path, root, pattern):
            return True
    return False


def _is_archived_session(provider: ProviderName, file_path: Path) -> bool:
    if provider != ProviderName.CODEX:
        return False
    return any(part.casefold() == "archived_sessions" for part in file_path.parts)


def _build_record(provider: ProviderName, root: Path, file_path: Path, size_bytes: int, mtime: float) -> SessionRecord:
    relative = relative_or_absolute(file_path, root)
    display_title = file_path.stem.strip() or relative

    return SessionRecord(
        id=_session_id(provider, file_path),
        provider=provider,
        path=file_path,
        root=root,
        title=display_title,
        size_bytes=size_bytes,
        modified_at=datetime.fromtimestamp(mtime, tz=timezone.utc),
        is_archived=_is_archived_session(provider, file_path),
    )


def scan_sessions(config: AppConfig, providers: set[ProviderName] | None = None) -> tuple[list[SessionRecord], ScanStats]:
    stats = ScanStats()
    sessions: list[SessionRecord] = []

    for provider_name, provider_config in config.providers.items():
        if providers and provider_name not in providers:
            continue
        if not provider_config.enabled:
            continue

        for root in provider_config.roots:
            expanded_root = root.expanduser()
            stats.scanned_roots += 1

            if not expanded_root.exists() or not expanded_root.is_dir():
                continue
            stats.existing_roots += 1

            seen: set[Path] = set()
            matched_for_root = 0

            for pattern in provider_config.include_globs:
                for candidate in expanded_root.glob(pattern):
                    if candidate in seen:
                        continue
                    seen.add(candidate)

                    if not candidate.is_file():
                        continue
                    if _is_excluded(candidate, expanded_root, provider_config.exclude_globs):
                        continue

                    try:
                        stat = candidate.stat()
                    except OSError:
                        stats.skipped_errors += 1
                        continue

                    sessions.append(
                        _build_record(
                            provider=provider_name,
                            root=expanded_root,
                            file_path=candidate,
                            size_bytes=stat.st_size,
                            mtime=stat.st_mtime,
                        )
                    )
                    stats.scanned_files += 1
                    matched_for_root += 1

                    if matched_for_root >= provider_config.max_files:
                        break

                if matched_for_root >= provider_config.max_files:
                    break

    sessions.sort(key=lambda item: item.modified_at, reverse=True)
    return sessions, stats
