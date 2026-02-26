from datetime import datetime, timezone

from clijanitor.models import ProviderName, SessionRecord
from clijanitor.services.deleter import delete_sessions


def test_delete_dry_run_keeps_file(tmp_path) -> None:
    sample = tmp_path / "session.jsonl"
    sample.write_text("{}", encoding="utf-8")

    session = SessionRecord(
        id="deadbeef",
        provider=ProviderName.CLAUDE_CODE,
        path=sample,
        root=tmp_path,
        title="session",
        size_bytes=sample.stat().st_size,
        modified_at=datetime.now(tz=timezone.utc),
    )

    outcome = delete_sessions([session], purge=False, dry_run=True)

    assert len(outcome.deleted) == 1
    assert len(outcome.failed) == 0
    assert sample.exists()
