from __future__ import annotations

from collections import Counter

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from .models import SessionRecord
from .services.deleter import DeleteOutcome
from .services.scanner import ScanStats
from .utils.paths import human_size, relative_or_absolute, shorten_middle
from .utils.timefmt import format_datetime

_THEME = Theme(
    {
        "title": "bold #E6EDF3",
        "accent": "#79C0FF",
        "muted": "#8B949E",
        "ok": "#3FB950",
        "warn": "#D29922",
        "danger": "#F85149",
        "header": "bold #A5D6FF",
        "label": "bold #9FB3C8",
    }
)

_console = Console(theme=_THEME, highlight=False, color_system="truecolor")


def get_console() -> Console:
    return _console


def _provider_label(raw: str) -> str:
    return raw.replace("_", " ")


def _session_state_label(session: SessionRecord) -> str:
    return "archived" if session.is_archived else "active"


def print_banner() -> None:
    brand = Text("CliJanitor", style="title")
    subtitle = Text("Minimal AI CLI Session Cleaner", style="muted")
    group = Group(brand, subtitle)
    _console.print(Panel(group, box=box.ROUNDED, border_style="accent", padding=(0, 2)))


def print_scan_summary(sessions: list[SessionRecord], stats: ScanStats) -> None:
    providers = Counter(item.provider.value for item in sessions)

    metrics = Table.grid(padding=(0, 2))
    metrics.add_row("[label]Sessions[/label]", f"[ok]{len(sessions)}[/ok]")
    metrics.add_row("[label]Roots Scanned[/label]", str(stats.scanned_roots))
    metrics.add_row("[label]Roots Found[/label]", str(stats.existing_roots))
    metrics.add_row("[label]Files Matched[/label]", str(stats.scanned_files))
    metrics.add_row("[label]Read Errors[/label]", str(stats.skipped_errors))

    by_provider = Table.grid(padding=(0, 2))
    for key in ["claude_code", "codex", "gemini"]:
        by_provider.add_row(f"[label]{_provider_label(key)}[/label]", str(providers.get(key, 0)))

    content = Group(metrics, Text(""), by_provider)
    _console.print(Panel(content, title="Scan Summary", border_style="accent", box=box.SQUARE, padding=(0, 1)))


def print_sessions_table(sessions: list[SessionRecord], limit: int = 200) -> None:
    if not sessions:
        _console.print("[warn]No sessions found.[/warn]")
        return

    table = Table(box=box.SIMPLE_HEAVY, header_style="header", show_lines=False)
    table.add_column("ID", style="accent", no_wrap=True)
    table.add_column("Provider", style="title", no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Title")
    table.add_column("Size", justify="right", no_wrap=True)
    table.add_column("Modified", no_wrap=True)
    table.add_column("Path")

    for session in sessions[:limit]:
        table.add_row(
            session.id[:10],
            _provider_label(session.provider.value),
            _session_state_label(session),
            shorten_middle(session.title, 34),
            human_size(session.size_bytes),
            format_datetime(session.modified_at),
            shorten_middle(str(session.path), 46),
        )

    _console.print(table)

    if len(sessions) > limit:
        _console.print(f"[muted]Showing {limit}/{len(sessions)} sessions. Use --limit to view more.[/muted]")


def print_session_detail(session: SessionRecord) -> None:
    info = Table.grid(padding=(0, 2))
    info.add_row("[label]ID[/label]", session.id)
    info.add_row("[label]Provider[/label]", _provider_label(session.provider.value))
    info.add_row("[label]State[/label]", _session_state_label(session))
    info.add_row("[label]Title[/label]", session.title)
    info.add_row("[label]Size[/label]", human_size(session.size_bytes))
    info.add_row("[label]Modified[/label]", format_datetime(session.modified_at))
    info.add_row("[label]Root[/label]", str(session.root))
    info.add_row("[label]Relative[/label]", relative_or_absolute(session.path, session.root))
    info.add_row("[label]Path[/label]", str(session.path))

    _console.print(Panel(info, title="Session Detail", border_style="accent", box=box.ROUNDED, padding=(0, 1)))


def print_doctor_table(rows: list[tuple[str, str, str]]) -> None:
    table = Table(box=box.MINIMAL_DOUBLE_HEAD, header_style="header")
    table.add_column("Provider", no_wrap=True)
    table.add_column("Root")
    table.add_column("Status", no_wrap=True)

    for provider, root, status in rows:
        color = "ok" if status == "OK" else "muted"
        table.add_row(_provider_label(provider), root, f"[{color}]{status}[/{color}]")

    _console.print(table)


def print_delete_outcome(outcome: DeleteOutcome, purge: bool, dry_run: bool) -> None:
    mode = "PURGE" if purge else "TRASH"
    if dry_run:
        mode = f"{mode} (DRY-RUN)"

    summary = Table.grid(padding=(0, 2))
    summary.add_row("[label]Mode[/label]", mode)
    summary.add_row("[label]Requested[/label]", str(outcome.requested_count))
    summary.add_row("[label]Deleted[/label]", f"[ok]{len(outcome.deleted)}[/ok]")
    summary.add_row("[label]Failed[/label]", f"[danger]{len(outcome.failed)}[/danger]")

    _console.print(Panel(summary, title="Delete Result", border_style="accent", box=box.ROUNDED, padding=(0, 1)))

    if outcome.failed:
        fail_table = Table(box=box.SIMPLE, header_style="header")
        fail_table.add_column("ID", no_wrap=True)
        fail_table.add_column("Path")
        fail_table.add_column("Error")
        for session, error in outcome.failed:
            fail_table.add_row(session.id[:10], shorten_middle(str(session.path), 44), shorten_middle(error, 56))
        _console.print(fail_table)
