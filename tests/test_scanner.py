from pathlib import Path

from clijanitor.config import AppConfig, ProviderConfig
from clijanitor.models import ProviderName
from clijanitor.services.scanner import scan_sessions


def test_scan_sessions_marks_codex_archived_directory(tmp_path: Path) -> None:
    codex_root = tmp_path / ".codex"
    sessions_root = codex_root / "sessions"
    archived_root = codex_root / "archived_sessions"
    sessions_root.mkdir(parents=True)
    archived_root.mkdir(parents=True)

    active_file = sessions_root / "active.jsonl"
    archived_file = archived_root / "archived.jsonl"
    active_file.write_text("active", encoding="utf-8")
    archived_file.write_text("archived", encoding="utf-8")

    config = AppConfig(
        config_path=tmp_path / "config.toml",
        app_home=tmp_path / ".clijanitor",
        logs_dir=tmp_path / ".clijanitor" / "logs",
        providers={
            ProviderName.CLAUDE_CODE: ProviderConfig(enabled=False),
            ProviderName.CODEX: ProviderConfig(
                enabled=True,
                roots=[sessions_root, archived_root],
                include_globs=["**/*.jsonl"],
                exclude_globs=[],
                max_files=100,
            ),
            ProviderName.GEMINI: ProviderConfig(enabled=False),
        },
    )

    sessions, stats = scan_sessions(config, {ProviderName.CODEX})

    assert stats.scanned_files == 2
    assert len(sessions) == 2

    by_name = {session.path.name: session for session in sessions}
    assert by_name["active.jsonl"].is_archived is False
    assert by_name["archived.jsonl"].is_archived is True
