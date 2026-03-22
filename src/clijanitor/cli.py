from __future__ import annotations

from datetime import date
import json

import typer

from .config import load_or_init_config, log_path
from .models import ArchiveScope, ProviderName, SessionRecord
from .services import append_delete_log, delete_sessions, filter_sessions, scan_sessions
from .ui import (
    get_console,
    print_banner,
    print_delete_outcome,
    print_doctor_table,
    print_scan_summary,
    print_session_detail,
    print_sessions_table,
)
from .utils.timefmt import parse_iso_date

app = typer.Typer(
    name="clijanitor",
    no_args_is_help=True,
    add_completion=False,
    help="Clean local AI CLI conversations with safe-by-default deletion.",
)
console = get_console()


def _parse_date(name: str, value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return parse_iso_date(value)
    except ValueError as exc:
        raise typer.BadParameter(f"{name} must be ISO date, e.g. 2026-01-31") from exc


def _provider_set(values: list[ProviderName] | None) -> set[ProviderName] | None:
    if not values:
        return None
    return set(values)


def _resolve_by_prefix(sessions: list[SessionRecord], raw_id: str) -> SessionRecord:
    matched = [item for item in sessions if item.id.startswith(raw_id)]
    if not matched:
        raise typer.BadParameter(f"Session id not found: {raw_id}")
    if len(matched) > 1:
        short = ", ".join(item.id[:10] for item in matched[:5])
        raise typer.BadParameter(f"Ambiguous id prefix '{raw_id}'. Candidates: {short}")
    return matched[0]


def _dedupe_sessions(sessions: list[SessionRecord]) -> list[SessionRecord]:
    seen: set[str] = set()
    output: list[SessionRecord] = []
    for item in sessions:
        if item.id in seen:
            continue
        seen.add(item.id)
        output.append(item)
    return output


@app.command()
def doctor() -> None:
    """Check configured roots and provider readiness."""
    config, created = load_or_init_config()
    print_banner()

    rows: list[tuple[str, str, str]] = []
    for provider_name, provider in config.providers.items():
        for root in provider.roots:
            expanded = root.expanduser()
            if not provider.enabled:
                status = "DISABLED"
            else:
                status = "OK" if expanded.exists() else "MISSING"
            rows.append((provider_name.value, str(expanded), status))

    print_doctor_table(rows)

    if created:
        console.print(f"[ok]Created default config:[/ok] {config.config_path}")
    console.print(f"[muted]Config:[/muted] {config.config_path}")
    console.print(f"[muted]Delete log:[/muted] {log_path(config)}")


@app.command()
def scan(
    provider: list[ProviderName] | None = typer.Option(None, "--provider", "-p", help="Limit providers."),
    limit: int = typer.Option(20, "--limit", min=1, help="Preview row limit."),
    json_output: bool = typer.Option(False, "--json", help="Output JSON list."),
) -> None:
    """Scan all configured conversation files."""
    config, _ = load_or_init_config()
    selected_providers = _provider_set(provider)

    print_banner()
    with console.status("[accent]Scanning local provider roots...[/accent]"):
        sessions, stats = scan_sessions(config, selected_providers)

    print_scan_summary(sessions, stats)

    if json_output:
        payload = [item.to_json_dict() for item in sessions]
        console.print_json(json.dumps(payload, ensure_ascii=False))
        return

    print_sessions_table(sessions, limit=limit)


@app.command(name="list")
def list_sessions(
    provider: list[ProviderName] | None = typer.Option(None, "--provider", "-p", help="Limit providers."),
    keyword: str | None = typer.Option(None, "--keyword", "-k", help="Filter title/path substring."),
    before: str | None = typer.Option(None, "--before", help="Only sessions older than date."),
    after: str | None = typer.Option(None, "--after", help="Only sessions newer than date."),
    min_size: int | None = typer.Option(None, "--min-size", help="Minimum bytes."),
    max_size: int | None = typer.Option(None, "--max-size", help="Maximum bytes."),
    archive_scope: ArchiveScope = typer.Option(ArchiveScope.ACTIVE, "--archive-scope", help="active, archived, or all."),
    limit: int = typer.Option(200, "--limit", min=1, help="Result limit on screen."),
) -> None:
    """List sessions with filters."""
    before_date = _parse_date("before", before)
    after_date = _parse_date("after", after)

    config, _ = load_or_init_config()
    print_banner()

    with console.status("[accent]Scanning local provider roots...[/accent]"):
        sessions, _ = scan_sessions(config, _provider_set(provider))

    filtered = filter_sessions(
        sessions,
        providers=_provider_set(provider),
        keyword=keyword,
        before=before_date,
        after=after_date,
        min_size=min_size,
        max_size=max_size,
        archive_scope=archive_scope,
    )

    console.print(f"[label]Matched:[/label] [ok]{len(filtered)}[/ok]")
    print_sessions_table(filtered, limit=limit)


@app.command()
def show(session_id: str = typer.Argument(..., help="Session ID (supports prefix).")) -> None:
    """Show one session detail."""
    config, _ = load_or_init_config()
    print_banner()

    with console.status("[accent]Scanning local provider roots...[/accent]"):
        sessions, _ = scan_sessions(config)

    session = _resolve_by_prefix(sessions, session_id)
    print_session_detail(session)


@app.command()
def delete(
    session_ids: list[str] | None = typer.Argument(None, help="Session IDs from list output."),
    provider: list[ProviderName] | None = typer.Option(None, "--provider", "-p", help="Limit providers."),
    keyword: str | None = typer.Option(None, "--keyword", "-k", help="Delete by keyword query."),
    before: str | None = typer.Option(None, "--before", help="Delete sessions older than date."),
    after: str | None = typer.Option(None, "--after", help="Delete sessions newer than date."),
    min_size: int | None = typer.Option(None, "--min-size", help="Minimum bytes."),
    max_size: int | None = typer.Option(None, "--max-size", help="Maximum bytes."),
    archive_scope: ArchiveScope = typer.Option(ArchiveScope.ACTIVE, "--archive-scope", help="active, archived, or all."),
    all_sessions: bool = typer.Option(False, "--all", help="Allow delete all matched sessions."),
    purge: bool = typer.Option(False, "--purge", help="Permanently delete instead of recycle bin."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no deletion."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip interactive confirmation."),
    preview_limit: int = typer.Option(30, "--preview-limit", min=1),
) -> None:
    """Delete selected sessions by IDs or query filters."""
    before_date = _parse_date("before", before)
    after_date = _parse_date("after", after)
    selected_provider_set = _provider_set(provider)

    config, _ = load_or_init_config()
    print_banner()

    with console.status("[accent]Scanning local provider roots...[/accent]"):
        sessions, _ = scan_sessions(config, selected_provider_set)

    targets: list[SessionRecord]
    if session_ids:
        targets = [_resolve_by_prefix(sessions, raw_id) for raw_id in session_ids]
    else:
        has_query = any(
            [
                provider,
                keyword,
                before_date,
                after_date,
                min_size is not None,
                max_size is not None,
            ]
        )
        if not has_query and not all_sessions:
            raise typer.BadParameter("Provide session IDs, or filters, or use --all explicitly.")

        targets = filter_sessions(
            sessions,
            providers=selected_provider_set,
            keyword=keyword,
            before=before_date,
            after=after_date,
            min_size=min_size,
            max_size=max_size,
            archive_scope=archive_scope,
        )

        if not targets:
            console.print("[warn]No sessions matched your query.[/warn]")
            raise typer.Exit(code=0)

    targets = _dedupe_sessions(targets)

    if not all_sessions and not session_ids and len(targets) == len(sessions):
        raise typer.BadParameter("Query matched all sessions. Add --all to confirm broad deletion intent.")

    console.print(f"[label]Delete candidates:[/label] [warn]{len(targets)}[/warn]")
    print_sessions_table(targets, limit=preview_limit)

    if not dry_run and not yes:
        mode = "permanently purge" if purge else "move to recycle bin"
        if not typer.confirm(f"Delete {len(targets)} sessions ({mode})?"):
            console.print("[muted]Cancelled.[/muted]")
            raise typer.Exit(code=0)

    outcome = delete_sessions(targets, purge=purge, dry_run=dry_run)
    append_delete_log(log_path(config), targets, outcome, purge=purge, dry_run=dry_run)
    print_delete_outcome(outcome, purge=purge, dry_run=dry_run)

@app.command()
def gui() -> None:
    """Launch desktop GUI."""
    from .gui import run as run_gui

    run_gui()
