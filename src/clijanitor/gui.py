from __future__ import annotations

import asyncio
import ctypes
from dataclasses import dataclass
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

import flet as ft

try:
    from . import __version__ as APP_VERSION
    from .config import AppConfig, load_or_init_config, log_path
    from .models import ArchiveScope, ProviderName, SessionRecord
    from .services import append_delete_log, delete_sessions, filter_sessions, scan_sessions
    from .services.scanner import ScanStats
    from .utils.paths import human_size, shorten_middle
    from .utils.timefmt import format_datetime
except ImportError:
    import sys

    package_root = Path(__file__).resolve().parents[1]
    if str(package_root) not in sys.path:
        sys.path.insert(0, str(package_root))

    from clijanitor import __version__ as APP_VERSION
    from clijanitor.config import AppConfig, load_or_init_config, log_path
    from clijanitor.models import ArchiveScope, ProviderName, SessionRecord
    from clijanitor.services import append_delete_log, delete_sessions, filter_sessions, scan_sessions
    from clijanitor.services.scanner import ScanStats
    from clijanitor.utils.paths import human_size, shorten_middle
    from clijanitor.utils.timefmt import format_datetime

_PROVIDER_ORDER = [ProviderName.CLAUDE_CODE, ProviderName.CODEX, ProviderName.GEMINI]
_PROVIDER_ACCENT = {
    ProviderName.CLAUDE_CODE: ("#E6F4F8", "#0F6B8F"),
    ProviderName.CODEX: ("#E9F7EF", "#1B7A4E"),
    ProviderName.GEMINI: ("#FFF3E6", "#A35B13"),
}
_PROVIDER_LABEL = {
    ProviderName.CLAUDE_CODE: "claude code",
    ProviderName.CODEX: "codex",
    ProviderName.GEMINI: "gemini",
}
_SORT_OPTIONS = [
    ("time_desc", "Time: Newest first"),
    ("time_asc", "Time: Oldest first"),
    ("size_desc", "Size: Largest first"),
    ("size_asc", "Size: Smallest first"),
]
_SCAN_TIMEOUT_SECONDS = 60
_SESSION_READ_BYTES = 120_000
_SESSION_RECENT_READ_BYTES = 480_000
_SUMMARY_MAX_CHARS = 160
_PREVIEW_LINE_LIMIT = 120
_PAGE_SIZE_DEFAULT = 30
_SCAN_MIN_LOADING_SECONDS = 0.0
_DESCRIPTION_STORE_FILE = "session_descriptions.json"
_DESCRIPTION_MARKER_KEY = "_clijanitor_description"
_DESCRIPTION_MARKER_SOURCE = "clijanitor"
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_IDE_REQUEST_PATTERNS = (
    re.compile(r"(?is)##\s*my request for codex\s*:\s*(.+)$"),
    re.compile(r"(?is)\bmy request for codex\s*:\s*(.+)$"),
    re.compile(r"(?is)##\s*my request\s*:\s*(.+)$"),
)
_NOISE_MARKERS = {
    "RESPONSE_ITEM",
    "EVENT_MSG",
    "TURN_CONTEXT",
    "TOKEN_COUNT",
    "AGENT_REASONING",
    "SESSION_META",
    "COMPACTED",
    "TASK_STARTED",
    "TASK_COMPLETED",
}
_COMMAND_NOISE_FRAGMENTS = (
    "<local-command-caveat>",
    "<local-command-stdout>",
    "<command-name>",
    "<command-message>",
    "<command-args>",
)
_USER_ROLES = {"user", "human", "prompt"}
_ASSISTANT_ROLES = {"assistant", "ai", "agent", "model", "bot"}
_NO_DIALOGUE_PREVIEW = "(No user/assistant conversation found)"
_RECENT_DIALOGUE_DIVIDER = "----- Recent Dialogue / 最近一次对话 -----"
_INPUT_TOKEN_KEYS = (
    "input_tokens",
    "prompt_tokens",
    "inputTokenCount",
    "promptTokenCount",
    "inputTokens",
    "promptTokens",
)
_OUTPUT_TOKEN_KEYS = (
    "output_tokens",
    "completion_tokens",
    "outputTokenCount",
    "completionTokenCount",
    "outputTokens",
    "completionTokens",
    "candidatesTokenCount",
)
_DIALOGUE_LINE_RE = re.compile(
    r"^\s*(user|human|prompt|assistant|ai|agent|model|bot)\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)


_RUNTIME_LOG_PATH = Path.home() / ".clijanitor" / "logs" / "runtime.log"
_APP_VERSION_LABEL = f"v{APP_VERSION}"


def _provider_label(provider: ProviderName) -> str:
    return _PROVIDER_LABEL.get(provider, provider.value.replace("_", " "))


def _runtime_log(message: str) -> None:
    try:
        _RUNTIME_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _RUNTIME_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message}\n")
    except Exception:
        pass


@dataclass(slots=True)
class SessionStats:
    user_turns: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None


class JanitorDesktop:
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.config: AppConfig
        self.created_config: bool
        self.config, self.created_config = load_or_init_config()
        _runtime_log(f"init config={self.config.config_path} created={self.created_config}")

        self.all_sessions: list[SessionRecord] = []
        self.filtered_sessions: list[SessionRecord] = []
        self.scan_stats = ScanStats()
        self.session_lookup: dict[str, SessionRecord] = {}
        self.selected_ids: set[str] = set()
        self.visible_session_cards: dict[str, ft.Container] = {}
        self.visible_session_checkboxes: dict[str, ft.Checkbox] = {}
        self.session_summaries: dict[str, str] = {}
        self.session_previews: dict[str, str] = {}
        self.session_stats: dict[str, SessionStats] = {}
        self.custom_descriptions = self._load_custom_descriptions()
        self.current_detail_session_id: str | None = None
        self.detail_original_summary = ""
        self.archive_scope = ArchiveScope.ACTIVE
        self.pending_delete_ids: tuple[str, ...] = ()

        self.current_page = 0
        self.scan_in_progress = False

        self.surface_bg = "#FFFFFFF0"
        self.surface_border = "#D6E1EB"
        self.surface_muted = "#F7FAFD"
        self.accent = "#1B7A4E"
        self.warning = "#C95A1A"
        self.preview_user_color = "#1C4F86"
        self.preview_user_bg = "#EAF3FF"
        self.preview_assistant_color = "#1B7A4E"
        self.preview_assistant_bg = "#EAF9F1"
        self.preview_entry_color = "#5A7088"
        self.preview_entry_bg = "#F1F5FA"
        self.panel_shadow = ft.BoxShadow(
            spread_radius=0,
            blur_radius=22,
            color="#102A4312",
            offset=ft.Offset(0, 7),
        )
        self.button_overlay_soft = {
            ft.ControlState.HOVERED: "#00000000",
            ft.ControlState.PRESSED: "#00000000",
        }
        self.button_overlay_solid = {
            ft.ControlState.HOVERED: "#00000000",
            ft.ControlState.PRESSED: "#00000000",
        }
        self.button_bg_soft = {
            ft.ControlState.DEFAULT: self.surface_bg,
            ft.ControlState.HOVERED: "#EEF4FA",
            ft.ControlState.PRESSED: "#E3ECF6",
            ft.ControlState.DISABLED: "#F5F8FB",
        }
        self.button_bg_muted = {
            ft.ControlState.DEFAULT: self.surface_muted,
            ft.ControlState.HOVERED: "#EEF4F9",
            ft.ControlState.PRESSED: "#E4EDF6",
            ft.ControlState.DISABLED: "#F6F9FC",
        }
        self.button_bg_accent = {
            ft.ControlState.DEFAULT: self.accent,
            ft.ControlState.HOVERED: "#176D46",
            ft.ControlState.PRESSED: "#145F3D",
            ft.ControlState.DISABLED: "#7FB69D",
        }
        self.button_bg_warning = {
            ft.ControlState.DEFAULT: self.warning,
            ft.ControlState.HOVERED: "#B65216",
            ft.ControlState.PRESSED: "#9F4813",
            ft.ControlState.DISABLED: "#DFA787",
        }
        self.button_bg_text_soft = {
            ft.ControlState.DEFAULT: "#00000000",
            ft.ControlState.HOVERED: "#EAF2FA",
            ft.ControlState.PRESSED: "#DCE8F5",
        }

        field_border_color = "#C9D7E4"
        field_focus_color = self.accent
        field_fill_color = self.surface_muted
        field_padding = ft.padding.symmetric(horizontal=12, vertical=11)
        input_field_style = {
            "border_radius": 14,
            "border_color": field_border_color,
            "focused_border_color": field_focus_color,
            "filled": True,
            "fill_color": field_fill_color,
            "dense": True,
            "text_size": 13,
            "content_padding": field_padding,
        }
        dropdown_style = {
            **input_field_style,
            "content_padding": ft.padding.symmetric(horizontal=12, vertical=12),
        }
        date_button_style = ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=11),
            bgcolor=self.button_bg_muted,
            color="#4D6278",
            side=ft.BorderSide(1, "#D3DFEA"),
            overlay_color=self.button_overlay_soft,
        )

        self.provider_select = ft.Dropdown(
            label="CLI Provider",
            options=[
                ft.dropdown.Option(
                    key=provider.value,
                    text=_provider_label(provider),
                )
                for provider in _PROVIDER_ORDER
            ],
            value=_PROVIDER_ORDER[0].value,
            **dropdown_style,
            on_select=self._on_apply,
        )
        self.keyword_input = ft.TextField(
            label="Keyword",
            hint_text="Search description (title/path as fallback)",
            prefix_icon=ft.Icons.SEARCH,
            **input_field_style,
            on_change=self._on_apply,
            on_submit=self._on_apply,
        )
        self.keyword_help_text = ft.Text(
            "Keyword mainly filters session description; title/path are fallback.",
            size=11,
            color="#6A7E93",
        )
        self.sort_select = ft.Dropdown(
            label="Sort",
            options=[
                ft.dropdown.Option(key=key, text=text)
                for key, text in _SORT_OPTIONS
            ],
            value="time_desc",
            **dropdown_style,
            on_select=self._on_apply,
        )
        self.before_input = ft.TextField(
            label="Before",
            hint_text="Select date",
            **input_field_style,
            read_only=True,
        )
        self.before_pick_button = ft.IconButton(
            icon=ft.Icons.CALENDAR_MONTH,
            style=date_button_style,
            tooltip="Select before date",
            on_click=self._on_open_before_date,
        )
        self.before_clear_button = ft.IconButton(
            icon=ft.Icons.CLOSE,
            style=date_button_style,
            tooltip="Clear before date",
            on_click=self._on_clear_before_date,
        )
        self.after_input = ft.TextField(
            label="After",
            hint_text="Select date",
            **input_field_style,
            read_only=True,
        )
        self.after_pick_button = ft.IconButton(
            icon=ft.Icons.CALENDAR_MONTH,
            style=date_button_style,
            tooltip="Select after date",
            on_click=self._on_open_after_date,
        )
        self.after_clear_button = ft.IconButton(
            icon=ft.Icons.CLOSE,
            style=date_button_style,
            tooltip="Clear after date",
            on_click=self._on_clear_after_date,
        )
        self.before_date_picker = ft.DatePicker(
            first_date=date(1970, 1, 1),
            last_date=date(2100, 12, 31),
            entry_mode=ft.DatePickerEntryMode.CALENDAR_ONLY,
            field_hint_text="YYYY-MM-DD",
            field_label_text="Before date",
            help_text="Select before date",
            cancel_text="Cancel",
            confirm_text="OK",
            error_format_text="Use YYYY-MM-DD",
            error_invalid_text="Please select a valid date",
            on_change=self._on_before_date_change,
        )
        self.after_date_picker = ft.DatePicker(
            first_date=date(1970, 1, 1),
            last_date=date(2100, 12, 31),
            entry_mode=ft.DatePickerEntryMode.CALENDAR_ONLY,
            field_hint_text="YYYY-MM-DD",
            field_label_text="After date",
            help_text="Select after date",
            cancel_text="Cancel",
            confirm_text="OK",
            error_format_text="Use YYYY-MM-DD",
            error_invalid_text="Please select a valid date",
            on_change=self._on_after_date_change,
        )
        self.limit_input = ft.TextField(
            label="Page Size",
            value="30",
            hint_text="10-200",
            text_align=ft.TextAlign.CENTER,
            **input_field_style,
            width=120,
            on_change=self._on_limit_change,
            on_blur=self._on_apply,
            on_submit=self._on_apply,
        )
        self.archive_scope_row = ft.Row(spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self._refresh_archive_scope_controls()

        self.dry_run_switch = ft.Switch(label="Dry-run", value=True, active_color="#1B7A4E")
        self.purge_switch = ft.Switch(label="Permanent delete", value=False, active_color="#C95A1A")
        self.dry_run_hint = ft.Text(
            "Dry-run: preview only; no files will be deleted, even if Permanent delete is on. (仅预览，不会真删除)",
            size=11,
            color="#6A7E93",
            expand=True,
        )

        self.metric_total = ft.Text("0", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")
        self.metric_active = ft.Text("0", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")
        self.metric_archived = ft.Text("0", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")
        self.metric_filtered = ft.Text("0", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")
        self.metric_selected = ft.Text("0", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")
        self.metric_size = ft.Text("0B", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")
        self.metric_roots = ft.Text("0/0", size=30, weight=ft.FontWeight.W_700, color="#132238", font_family="Segoe UI")

        self.safe_hint_text = ft.TextField(
            value="Safe by default: recycle bin first",
            read_only=True,
            multiline=False,
            border=ft.InputBorder.NONE,
            dense=True,
            content_padding=ft.padding.symmetric(horizontal=0, vertical=0),
            bgcolor="transparent",
            color="#3E5A74",
            text_size=12,
            enable_interactive_selection=True,
        )
        self.status_text = ft.TextField(
            value="Ready",
            read_only=True,
            multiline=False,
            border=ft.InputBorder.NONE,
            dense=True,
            content_padding=ft.padding.symmetric(horizontal=0, vertical=0),
            bgcolor="transparent",
            color="#5A6C7F",
            text_size=12,
            enable_interactive_selection=True,
        )
        self.page_text = ft.Text("1/1 | 0", size=11, color="#5A6C7F", selectable=True)
        self.prev_page_button = ft.OutlinedButton(
            "Prev",
            on_click=self._on_prev_page,
            disabled=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=10),
                side=ft.BorderSide(1, "#CCD8E4"),
                color="#36526D",
                bgcolor=self.button_bg_soft,
                overlay_color=self.button_overlay_soft,
            ),
        )
        self.next_page_button = ft.OutlinedButton(
            "Next",
            on_click=self._on_next_page,
            disabled=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=10),
                side=ft.BorderSide(1, "#CCD8E4"),
                color="#36526D",
                bgcolor=self.button_bg_soft,
                overlay_color=self.button_overlay_soft,
            ),
        )

        self.session_column = ft.Column(spacing=10, expand=True, scroll=ft.ScrollMode.AUTO)

        self.detail_title = ft.Text(
            "No session selected",
            size=18,
            weight=ft.FontWeight.W_600,
            font_family="Segoe UI",
            color="#132238",
            selectable=True,
        )
        self.detail_meta = ft.Text("", size=12, color="#496079", selectable=True)
        self.detail_stats = ft.Text("", size=11, color="#5A7088", selectable=True)
        self.detail_summary = ft.TextField(
            value="",
            hint_text="Select a session to load and edit description.",
            read_only=True,
            multiline=True,
            min_lines=2,
            max_lines=4,
            width=324,
            border_radius=14,
            border_color="#C9D8E4",
            focused_border_color=self.accent,
            bgcolor=self.surface_muted,
            enable_interactive_selection=True,
            on_change=self._on_detail_summary_change,
        )
        self.save_description_button = ft.FilledButton(
            "Save Description",
            on_click=self._on_save_description,
            disabled=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=12),
                bgcolor=self.button_bg_accent,
                color="#FFFFFF",
                padding=ft.padding.symmetric(horizontal=14, vertical=11),
                overlay_color=self.button_overlay_solid,
            ),
        )
        self.open_session_file_button = ft.OutlinedButton(
            "Open Session File",
            on_click=self._on_open_session_file,
            disabled=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=10),
                side=ft.BorderSide(1, "#CCD8E4"),
                color="#35516C",
                bgcolor=self.button_bg_soft,
                overlay_color=self.button_overlay_soft,
            ),
        )
        self.detail_preview_list = ft.Column(
            controls=[],
            spacing=6,
            tight=True,
            scroll=ft.ScrollMode.AUTO,
        )
        self.detail_preview = ft.Container(
            width=324,
            height=356,
            border_radius=14,
            border=ft.border.all(1, "#C9D8E4"),
            bgcolor=self.surface_muted,
            padding=ft.padding.symmetric(horizontal=8, vertical=8),
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            content=self.detail_preview_list,
        )
        self.detail_path = ft.Text("", size=12, selectable=True, color="#2F4F6D")
        self.detail_root = ft.Text("", size=12, selectable=True, color="#2F4F6D")
        self.detail_id = ft.Text("", size=12, selectable=True, color="#2F4F6D")

        self.loading_overlay = ft.Container(
            visible=False,
            left=0,
            top=0,
            right=0,
            bottom=0,
            bgcolor="#1D2A3526",
            alignment=ft.Alignment(0, 0),
            content=ft.Container(
                padding=ft.padding.symmetric(horizontal=28, vertical=22),
                border_radius=18,
                bgcolor="#FFFFFFF2",
                border=ft.border.all(1, "#D6E0E9"),
                content=ft.Column(
                    [
                        ft.ProgressRing(width=68, height=68, color="#1B7A4E", stroke_width=6),
                        ft.Text("Scanning sessions...", size=13, color="#47617B"),
                    ],
                    spacing=10,
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    tight=True,
                ),
            ),
        )
        self.delete_confirm_text = ft.Text("", size=13)
        self.delete_confirm_dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Confirm Delete", font_family="Segoe UI", weight=ft.FontWeight.W_600),
            content=self.delete_confirm_text,
            actions=[
                ft.TextButton(
                    "Cancel",
                    style=ft.ButtonStyle(
                        color="#35516C",
                        bgcolor=self.button_bg_text_soft,
                        overlay_color=self.button_overlay_soft,
                    ),
                    on_click=self._on_delete_dialog_cancel,
                ),
                ft.FilledButton(
                    "Delete",
                    style=ft.ButtonStyle(
                        bgcolor=self.button_bg_warning,
                        color="#FFFFFF",
                        overlay_color=self.button_overlay_solid,
                    ),
                    on_click=self._on_delete_dialog_confirm,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.delete_button: ft.FilledButton | None = None
        self.rescan_button: ft.FilledButton | None = None
        self.metrics_container = ft.Container()
        self.metrics_toggle_button: ft.OutlinedButton | None = None
        self.header_panel = ft.Container()
        self.filters_panel = ft.Container()
        self.main_panel = ft.Container()
        self.detail_panel = ft.Container()

    def build(self) -> None:
        _runtime_log("build:start")
        self._configure_page()
        self._build_shell()
        self.page.update()
        self.page.run_task(self._startup_sequence)
        _runtime_log("build:startup_task_scheduled")

    def _configure_page(self) -> None:
        self.page.title = f"CliJanitor Desktop {_APP_VERSION_LABEL}"
        self.page.padding = 0
        self.page.spacing = 0
        self.page.scroll = ft.ScrollMode.HIDDEN
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.window.width = 1660
        self.page.window.height = 980
        self.page.window.min_width = 1360
        self.page.window.min_height = 820

        self.page.theme = ft.Theme(font_family="Segoe UI", color_scheme_seed=self.accent)
        icon_path = _resolve_window_icon()
        if icon_path:
            self.page.window.icon = icon_path
        # If app starts in hidden mode, make it visible after window/icon setup.
        self.page.window.visible = True

    def _build_shell(self) -> None:
        self.header_panel = self._section_wrapper(
            self._build_header(),
            initial_offset=ft.Offset(0, -0.04),
            expand=False,
        )
        self.filters_panel = self._section_wrapper(
            self._build_filters_panel(),
            initial_offset=ft.Offset(-0.04, 0),
            expand=True,
        )
        self.main_panel = self._section_wrapper(
            self._build_main_panel(),
            initial_offset=ft.Offset(0, 0.04),
            expand=True,
        )
        self.detail_panel = self._section_wrapper(
            self._build_detail_panel(),
            initial_offset=ft.Offset(0.04, 0),
            expand=True,
        )

        shell = ft.Container(
            expand=True,
            padding=24,
            content=ft.Column(
                [
                    self.header_panel,
                    ft.Row(
                        [
                            ft.Container(content=self.filters_panel, width=320),
                            ft.Container(content=self.main_panel, expand=True),
                            ft.Container(content=self.detail_panel, width=360),
                        ],
                        spacing=16,
                        expand=False,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    ),
                ],
                spacing=16,
                expand=True,
                scroll=ft.ScrollMode.AUTO,
            ),
        )

        backdrop = ft.Stack(
            expand=True,
            controls=[
                ft.Container(
                    expand=True,
                    gradient=ft.LinearGradient(
                        begin=ft.Alignment(-1, -1),
                        end=ft.Alignment(1, 1),
                        colors=["#F6FBFA", "#F2F6FA", "#FBFCF8"],
                    ),
                ),
                ft.Container(
                    width=420,
                    height=420,
                    left=-140,
                    top=-150,
                    border_radius=210,
                    bgcolor="#D7ECE4",
                    opacity=0.52,
                ),
                ft.Container(
                    width=340,
                    height=340,
                    right=-110,
                    top=10,
                    border_radius=170,
                    bgcolor="#E9EEF9",
                    opacity=0.45,
                ),
                shell,
                self.loading_overlay,
            ],
        )

        for picker in (self.before_date_picker, self.after_date_picker):
            if picker not in self.page.overlay:
                self.page.overlay.append(picker)

        self.page.add(backdrop)

    def _section_wrapper(self, content: ft.Control, initial_offset: ft.Offset, expand: bool = True) -> ft.Container:
        return ft.Container(
            content=content,
            expand=expand,
            opacity=0,
            offset=initial_offset,
            animate_opacity=ft.Animation(560, ft.AnimationCurve.EASE_OUT_CUBIC),
            animate_offset=ft.Animation(560, ft.AnimationCurve.EASE_OUT_CUBIC),
        )

    def _build_header(self) -> ft.Control:
        self.rescan_button = ft.FilledButton(
            "Scan",
            icon=ft.Icons.SEARCH,
            icon_color="#FFFFFF",
            on_click=self._on_rescan,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=12),
                bgcolor=self.button_bg_accent,
                overlay_color=self.button_overlay_solid,
                color="#FFFFFF",
                padding=ft.padding.symmetric(horizontal=16, vertical=12),
            ),
        )

        return ft.Container(
            padding=ft.padding.symmetric(horizontal=22, vertical=18),
            border_radius=20,
            border=ft.border.all(1, self.surface_border),
            bgcolor=self.surface_bg,
            shadow=self.panel_shadow,
            content=ft.Row(
                [
                    ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Text(
                                        "CliJanitor Desktop",
                                        size=34,
                                        weight=ft.FontWeight.W_700,
                                        color="#132238",
                                        font_family="Segoe UI",
                                    ),
                                    ft.Container(
                                        padding=ft.padding.symmetric(horizontal=10, vertical=5),
                                        border_radius=999,
                                        bgcolor="#EAF3FF",
                                        border=ft.border.all(1, "#BFD1E8"),
                                        content=ft.Text(
                                            _APP_VERSION_LABEL,
                                            size=12,
                                            weight=ft.FontWeight.W_600,
                                            color="#2E4C69",
                                            selectable=True,
                                        ),
                                    ),
                                ],
                                spacing=10,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            ft.Text(
                                "Premium minimal workspace for Claude Code / Codex / Gemini session cleanup",
                                size=13,
                                color="#4E6178",
                            ),
                        ],
                        spacing=4,
                    ),
                    ft.Column(
                        [
                            ft.Row(
                                [
                                    self.rescan_button,
                                    ft.Column(
                                        [
                                            self.safe_hint_text,
                                            self.status_text,
                                        ],
                                        spacing=4,
                                        horizontal_alignment=ft.CrossAxisAlignment.END,
                                    ),
                                ],
                                spacing=10,
                                alignment=ft.MainAxisAlignment.END,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                        ],
                        spacing=0,
                        horizontal_alignment=ft.CrossAxisAlignment.END,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _build_filters_panel(self) -> ft.Control:
        self.delete_button = ft.FilledButton(
            "Delete Selected",
            on_click=self._on_delete_request,
            disabled=True,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=11),
                bgcolor=self.button_bg_warning,
                overlay_color=self.button_overlay_solid,
                color="#FFFFFF",
                padding=ft.padding.symmetric(vertical=12),
            ),
        )

        controls = ft.Column(
            [
                ft.Text("Filters", size=21, weight=ft.FontWeight.W_600, color="#132238", font_family="Segoe UI"),
                ft.Text(
                    "Filters apply automatically (实时生效，无需 Apply).",
                    size=11,
                    color="#6A7E93",
                ),
                ft.Text("Provider", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                self.provider_select,
                self.keyword_input,
                self.keyword_help_text,
                self.sort_select,
                ft.Text("Date", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                ft.Row(
                    [
                        ft.Container(content=self.before_input, expand=True),
                        self.before_pick_button,
                        self.before_clear_button,
                    ],
                    spacing=4,
                ),
                ft.Row(
                    [
                        ft.Container(content=self.after_input, expand=True),
                        self.after_pick_button,
                        self.after_clear_button,
                    ],
                    spacing=4,
                ),
                ft.Text("Pagination", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                self.limit_input,
                ft.OutlinedButton(
                    "Reset Filters",
                    on_click=self._on_reset,
                    style=ft.ButtonStyle(
                        shape=ft.RoundedRectangleBorder(radius=11),
                        side=ft.BorderSide(1, "#CCD8E4"),
                        color="#35516C",
                        bgcolor=self.button_bg_soft,
                        padding=ft.padding.symmetric(vertical=12),
                        overlay_color=self.button_overlay_soft,
                    ),
                ),
                ft.Divider(height=1, color="#D8E1EA"),
                ft.Text("Delete Mode", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                ft.Row(
                    [self.dry_run_switch, self.dry_run_hint],
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.purge_switch,
                self.delete_button,
                ft.Text(
                    f"Config: {self.config.config_path}",
                    size=11,
                    color="#6A7E93",
                    selectable=True,
                ),
            ],
            spacing=10,
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )

        return ft.Container(
            padding=18,
            border_radius=20,
            border=ft.border.all(1, self.surface_border),
            bgcolor=self.surface_bg,
            shadow=self.panel_shadow,
            expand=True,
            content=controls,
        )

    def _build_main_panel(self) -> ft.Control:
        cards = ft.ResponsiveRow(
            controls=[
                ft.Container(content=self._metric_card("Total", self.metric_total), col={"sm": 6, "md": 4, "xl": 3}),
                ft.Container(content=self._metric_card("Active", self.metric_active), col={"sm": 6, "md": 4, "xl": 3}),
                ft.Container(content=self._metric_card("Archived", self.metric_archived), col={"sm": 6, "md": 4, "xl": 3}),
                ft.Container(content=self._metric_card("Filtered", self.metric_filtered), col={"sm": 6, "md": 4, "xl": 3}),
                ft.Container(content=self._metric_card("Selected", self.metric_selected), col={"sm": 6, "md": 6, "xl": 4}),
                ft.Container(content=self._metric_card("Filtered Size", self.metric_size), col={"sm": 6, "md": 6, "xl": 4}),
                ft.Container(content=self._metric_card("Roots", self.metric_roots), col={"sm": 12, "md": 12, "xl": 4}),
            ],
            run_spacing=10,
            spacing=10,
        )

        self.metrics_container = ft.Container(content=cards, visible=True)
        self.metrics_toggle_button = ft.OutlinedButton(
            "Hide",
            on_click=self._on_toggle_metrics,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=10),
                side=ft.BorderSide(1, "#CCD8E4"),
                color="#35516C",
                bgcolor=self.button_bg_soft,
                overlay_color=self.button_overlay_soft,
            ),
        )
        metrics_header = ft.Row(
            [
                ft.Text("Metrics", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                self.metrics_toggle_button,
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        selection_toolbar = ft.Container(
            padding=ft.padding.symmetric(horizontal=12, vertical=10),
            border_radius=14,
            bgcolor="#F8FBFD",
            border=ft.border.all(1, "#D8E2EA"),
            content=ft.Row(
                [
                    ft.Text("Selection", size=11, weight=ft.FontWeight.W_600, color="#5D738B"),
                    ft.OutlinedButton(
                        "All",
                        tooltip="Select all sessions",
                        on_click=self._on_select_all,
                        style=ft.ButtonStyle(
                            shape=ft.RoundedRectangleBorder(radius=10),
                            side=ft.BorderSide(1, "#CCD8E4"),
                            color="#35516C",
                            bgcolor=self.button_bg_soft,
                            overlay_color=self.button_overlay_soft,
                        ),
                    ),
                    ft.OutlinedButton(
                        "Visible",
                        tooltip="Select all visible sessions",
                        on_click=self._on_select_all_filtered,
                        style=ft.ButtonStyle(
                            shape=ft.RoundedRectangleBorder(radius=10),
                            side=ft.BorderSide(1, "#CCD8E4"),
                            color="#35516C",
                            bgcolor=self.button_bg_soft,
                            overlay_color=self.button_overlay_soft,
                        ),
                    ),
                    ft.OutlinedButton(
                        "Skip Archived",
                        tooltip="Remove archived sessions from current selection",
                        on_click=self._on_exclude_archived_selection,
                        style=ft.ButtonStyle(
                            shape=ft.RoundedRectangleBorder(radius=10),
                            side=ft.BorderSide(1, "#E1C99E"),
                            color="#8A5A14",
                            bgcolor="#FFF6EA",
                            overlay_color=self.button_overlay_soft,
                        ),
                    ),
                    ft.OutlinedButton(
                        "Clear",
                        tooltip="Clear current selection",
                        on_click=self._on_clear_selection,
                        style=ft.ButtonStyle(
                            shape=ft.RoundedRectangleBorder(radius=10),
                            side=ft.BorderSide(1, "#CCD8E4"),
                            color="#35516C",
                            bgcolor=self.button_bg_soft,
                            overlay_color=self.button_overlay_soft,
                        ),
                    ),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        session_header = ft.Column(
            [
                ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text("Sessions", size=21, weight=ft.FontWeight.W_600, color="#132238", font_family="Segoe UI"),
                                self.archive_scope_row,
                            ],
                            spacing=6,
                            tight=True,
                        ),
                        ft.Container(expand=True),
                        ft.Row(
                            [self.prev_page_button, self.page_text, self.next_page_button],
                            spacing=8,
                            alignment=ft.MainAxisAlignment.END,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                selection_toolbar,
            ],
            spacing=10,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )

        sessions_container = ft.Container(
            height=460,
            border_radius=14,
            bgcolor=self.surface_bg,
            border=ft.border.all(1, "#D8E2EA"),
            padding=10,
            content=self.session_column,
        )

        return ft.Container(
            padding=18,
            border_radius=20,
            border=ft.border.all(1, self.surface_border),
            bgcolor=self.surface_bg,
            shadow=self.panel_shadow,
            expand=True,
            content=ft.Column(
                [
                    metrics_header,
                    self.metrics_container,
                    ft.Divider(height=1, color="#D8E1EA"),
                    session_header,
                    sessions_container,
                ],
                spacing=12,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )

    def _build_detail_panel(self) -> ft.Control:
        return ft.Container(
            padding=18,
            border_radius=20,
            border=ft.border.all(1, self.surface_border),
            bgcolor=self.surface_bg,
            shadow=self.panel_shadow,
            expand=True,
            content=ft.Column(
                [
                    ft.Text("Detail", size=21, weight=ft.FontWeight.W_600, color="#132238", font_family="Segoe UI"),
                    ft.Divider(height=1, color="#D8E1EA"),
                    self.detail_title,
                    self.detail_meta,
                    self.detail_stats,
                    ft.Row(
                        [
                            ft.Text("Description", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                            ft.Container(
                                content=self.save_description_button,
                                expand=True,
                                alignment=ft.Alignment(1, 0),
                            ),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.detail_summary,
                    ft.Text("Text is selectable. Edit description then Save to persist.", size=11, color="#6A7E93"),
                    ft.Text("Conversation Preview", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                    self.detail_preview,
                    ft.Row(
                        [
                            ft.Text("Path", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                            ft.Container(
                                content=self.open_session_file_button,
                                expand=True,
                                alignment=ft.Alignment(1, 0),
                            ),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.detail_path,
                    ft.Text("Root", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                    self.detail_root,
                    ft.Text("Session ID", size=12, weight=ft.FontWeight.W_500, color="#3E5672"),
                    self.detail_id,
                    ft.Divider(height=1, color="#D8E1EA"),
                    ft.Text(
                        f"Delete log: {log_path(self.config)}",
                        size=11,
                        color="#6A7E93",
                        selectable=True,
                    ),
                ],
                spacing=8,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )

    def _metric_card(self, label: str, value: ft.Text) -> ft.Control:
        return ft.Container(
            padding=ft.padding.symmetric(horizontal=12, vertical=10),
            border_radius=14,
            border=ft.border.all(1, "#D6E2EC"),
            bgcolor="#FAFCFF",
            content=ft.Column(
                [
                    ft.Text(label, size=11, weight=ft.FontWeight.W_500, color="#5D738B"),
                    value,
                ],
                spacing=2,
            ),
        )

    async def _reveal_sections(self) -> None:
        for section in [self.header_panel, self.filters_panel, self.main_panel, self.detail_panel]:
            section.opacity = 1
            section.offset = ft.Offset(0, 0)
        self.page.update()

    async def _startup_sequence(self) -> None:
        _runtime_log("startup:begin")
        try:
            await self._reveal_sections()
            _runtime_log("startup:revealed")
            await self._scan_sessions_async(initial=True)
            _runtime_log("startup:scan_done")
        except Exception as exc:  # noqa: BLE001
            _runtime_log(f"startup:error {exc}")
            self._toggle_loading(False)
            self.status_text.value = f"Startup failed: {exc}"
            self._show_snack(f"Startup failed: {exc}", error=True)

    async def _scan_on_demand(self) -> None:
        await self._scan_sessions_async(initial=False)

    def _picker_value_to_date(self, value: object) -> date | None:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return None

    def _open_date_picker(self, picker: ft.DatePicker, raw_value: str | None) -> None:
        try:
            selected = self._parse_optional_date("Date", raw_value)
        except ValueError:
            selected = None
        picker.value = selected or date.today()
        picker.open = True
        self.page.update()

    def _on_open_before_date(self, e: ft.ControlEvent) -> None:
        self._open_date_picker(self.before_date_picker, self.before_input.value)

    def _on_open_after_date(self, e: ft.ControlEvent) -> None:
        self._open_date_picker(self.after_date_picker, self.after_input.value)

    def _on_before_date_change(self, e: ft.ControlEvent) -> None:
        selected = self._picker_value_to_date(e.control.value)
        self.before_input.value = selected.isoformat() if selected else ""
        self._apply_filters()

    def _on_after_date_change(self, e: ft.ControlEvent) -> None:
        selected = self._picker_value_to_date(e.control.value)
        self.after_input.value = selected.isoformat() if selected else ""
        self._apply_filters()

    def _on_clear_before_date(self, e: ft.ControlEvent) -> None:
        self.before_input.value = ""
        self.before_date_picker.value = None
        self._apply_filters()

    def _on_clear_after_date(self, e: ft.ControlEvent) -> None:
        self.after_input.value = ""
        self.after_date_picker.value = None
        self._apply_filters()

    def _parse_optional_date(self, label: str, raw: str | None) -> date | None:
        value = (raw or "").strip()
        if not value:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{label} must be YYYY-MM-DD")

    def _parse_optional_int(self, label: str, raw: str | None) -> int | None:
        value = (raw or "").strip()
        if not value:
            return None
        try:
            parsed = int(value)
        except ValueError as exc:
            raise ValueError(f"{label} must be an integer") from exc
        if parsed < 0:
            raise ValueError(f"{label} must be >= 0")
        return parsed

    def _parse_limit(self) -> int:
        value = (self.limit_input.value or "").strip()
        if not value:
            return _PAGE_SIZE_DEFAULT
        try:
            limit = int(value)
        except ValueError as exc:
            raise ValueError("Page Size must be an integer") from exc
        if limit < 10:
            return 10
        if limit > 200:
            return 200
        return limit

    def _contains_cjk(self, raw: str) -> bool:
        return bool(_CJK_RE.search(raw or ""))

    def _looks_noise_text(self, raw: str) -> bool:
        text = self._extract_ide_request_text(raw or "")
        text = (text or "").strip()
        if not text:
            return True
        if _TIMESTAMP_RE.match(text):
            return True

        marker = text.rstrip(":").upper()
        if marker in _NOISE_MARKERS:
            return True

        lowered = text.lower()
        noise_fragments = (
            "# agents.md instructions",
            "<environment_context>",
            "<permissions instructions>",
            "<collaboration_mode>",
            "## active file:",
            "## open tabs:",
            *_COMMAND_NOISE_FRAGMENTS,
        )
        if any(fragment in lowered for fragment in noise_fragments):
            return True

        if re.fullmatch(r"[A-Z_]{4,}:?", text):
            return True

        return False

    def _extract_ide_request_text(self, raw: str) -> str:
        text = (raw or "").strip()
        if not text:
            return ""

        for pattern in _IDE_REQUEST_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            candidate = " ".join((match.group(1) or "").replace("\r", " ").split())
            if candidate:
                return candidate

        return text

    def _is_user_role(self, role: str) -> bool:
        return (role or "").strip().lower() in _USER_ROLES

    def _is_assistant_role(self, role: str) -> bool:
        return (role or "").strip().lower() in _ASSISTANT_ROLES

    def _normalize_preview_role(self, role: str) -> str:
        normalized = (role or "").strip().lower()
        if self._is_user_role(normalized):
            return "user"
        if self._is_assistant_role(normalized):
            return "assistant"
        return ""

    def _is_reasoning_payload(self, payload: object) -> bool:
        if not isinstance(payload, dict):
            return False

        keys = ("type", "record_type", "event", "kind", "message_type", "payload_type")
        markers = (
            "reasoning",
            "thinking",
            "thought",
            "analysis",
            "chain_of_thought",
            "agent_reasoning",
            "deliberation",
        )
        for key in keys:
            value = payload.get(key)
            if not isinstance(value, str):
                continue
            lowered = value.strip().lower()
            if any(marker in lowered for marker in markers):
                return True
        return False

    def _extract_assistant_visible_text(self, payload: object, depth: int = 0) -> str:
        if payload is None or depth > 5:
            return ""

        if isinstance(payload, str):
            return self._short(self._extract_ide_request_text(payload), 420)

        if isinstance(payload, (int, float, bool)):
            return str(payload)

        if isinstance(payload, list):
            parts: list[str] = []
            for item in payload[:12]:
                fragment = self._extract_assistant_visible_text(item, depth + 1)
                if fragment:
                    parts.append(fragment)
            return self._short(" ".join(parts), 500)

        if isinstance(payload, dict):
            if self._is_reasoning_payload(payload):
                return ""

            item_type = str(payload.get("type") or "").strip().lower()
            if item_type in {"reasoning", "thinking", "analysis", "agent_reasoning"}:
                return ""

            # Typical final assistant output blocks in modern structured payloads.
            if item_type in {"output_text", "text", "final", "answer"}:
                for key in ("text", "content", "value", "message"):
                    if key in payload:
                        fragment = self._extract_assistant_visible_text(payload.get(key), depth + 1)
                        if fragment:
                            return fragment

            if "content" in payload:
                fragment = self._extract_assistant_visible_text(payload.get("content"), depth + 1)
                if fragment:
                    return fragment

            for key in ("output", "response", "final", "answer", "message", "text", "value"):
                if key in payload:
                    fragment = self._extract_assistant_visible_text(payload.get(key), depth + 1)
                    if fragment:
                        return fragment

            for key, value in payload.items():
                if key in {"reasoning", "thinking", "analysis", "chain_of_thought", "cot", "scratchpad"}:
                    continue
                fragment = self._extract_assistant_visible_text(value, depth + 1)
                if fragment:
                    return fragment

        return ""

    def _first_sentence(self, raw: str) -> str:
        text = " ".join((raw or "").replace("\r", " ").split())
        if not text:
            return ""

        match = re.search(r"[\u3002\uff01\uff1f!?]|(?<!\.)\.(?=\s|$)", text)
        if match:
            return text[: match.end()].strip()

        return text

    def _pick_summary(self, lines: list[tuple[str, str]]) -> str:
        if not lines:
            return ""

        for role, message in lines:
            if self._is_user_role(role):
                candidate = self._first_sentence(message)
                if candidate and not self._looks_noise_text(candidate):
                    return candidate

        for role, message in lines:
            if self._is_user_role(role) and message and not self._looks_noise_text(message):
                return message

        for _role, message in lines:
            if self._contains_cjk(message) and not self._looks_noise_text(message):
                return message

        for _role, message in lines:
            if message and not self._looks_noise_text(message):
                return message

        return lines[0][1]

    def _pick_first_user_message(
        self,
        lines: list[tuple[str, str]],
        use_first_sentence: bool = False,
    ) -> str | None:
        for role, message in lines:
            if self._is_user_role(role):
                source = self._first_sentence(message) if use_first_sentence else message
                candidate = self._short(source, _SUMMARY_MAX_CHARS)
                if candidate and not self._looks_noise_text(candidate):
                    return candidate
        return None

    def _extract_marked_description(self, payload: object, depth: int = 0) -> str | None:
        if depth > 5:
            return None

        if isinstance(payload, dict):
            marker_value = payload.get(_DESCRIPTION_MARKER_KEY)
            if isinstance(marker_value, str) and marker_value.strip():
                return self._short(marker_value.strip(), _SUMMARY_MAX_CHARS)

            if str(payload.get("updated_by") or "").strip().lower() == _DESCRIPTION_MARKER_SOURCE:
                for key in ("summary", "description", "title", "name"):
                    value = payload.get(key)
                    if isinstance(value, str) and value.strip():
                        return self._short(value.strip(), _SUMMARY_MAX_CHARS)

            for key in ("payload", "metadata", "meta", "session", "data", "message"):
                if key not in payload:
                    continue
                nested = self._extract_marked_description(payload.get(key), depth + 1)
                if nested:
                    return nested

        if isinstance(payload, list):
            for item in payload[:20]:
                nested = self._extract_marked_description(item, depth + 1)
                if nested:
                    return nested

        return None

    def _short(self, raw: str, limit: int) -> str:
        compact = " ".join((raw or "").replace("\r", " ").split())
        if not compact:
            return ""
        if len(compact) <= limit:
            return compact
        return compact[: max(0, limit - 3)].rstrip() + "..."

    def _extract_fragment(self, payload: object, depth: int = 0) -> str:
        if payload is None or depth > 4:
            return ""
        if isinstance(payload, str):
            return self._short(self._extract_ide_request_text(payload), 420)
        if isinstance(payload, (int, float, bool)):
            return str(payload)
        if isinstance(payload, list):
            parts: list[str] = []
            for item in payload[:6]:
                fragment = self._extract_fragment(item, depth + 1)
                if fragment:
                    parts.append(fragment)
                if len(" ".join(parts)) > 500:
                    break
            return self._short(" ".join(parts), 500)
        if isinstance(payload, dict):
            priority_keys = [
                "text",
                "content",
                "message",
                "value",
                "prompt",
                "response",
                "input",
                "output",
                "summary",
                "title",
                "body",
                "excerpt",
            ]
            for key in priority_keys:
                if key in payload:
                    fragment = self._extract_fragment(payload.get(key), depth + 1)
                    if fragment:
                        return fragment
            for value in payload.values():
                fragment = self._extract_fragment(value, depth + 1)
                if fragment:
                    return fragment
        return ""

    def _message_role(self, payload: dict[str, object]) -> str:
        for key in ("role", "speaker", "author", "type"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
        return "entry"

    def _append_preview_line(self, lines: list[tuple[str, str]], role: str, message: str) -> bool:
        normalized_role = self._normalize_preview_role(role)
        normalized_message = " ".join((message or "").replace("\r", " ").split())
        if not normalized_role or not normalized_message:
            return False

        if self._looks_noise_text(normalized_message):
            return False

        if lines:
            last_role, last_message = lines[-1]
            if last_role == normalized_role and last_message == normalized_message:
                return False

        lines.append((normalized_role, normalized_message))
        return True

    def _collect_messages(self, payload: object, max_lines: int | None = _PREVIEW_LINE_LIMIT) -> list[tuple[str, str]]:
        if isinstance(payload, list):
            lines: list[tuple[str, str]] = []
            items = payload if max_lines is None else payload[: max(240, max_lines * 2)]
            for item in items:
                if isinstance(item, dict):
                    if self._is_reasoning_payload(item):
                        continue
                    role = self._message_role(item)
                    if self._is_assistant_role(role):
                        message = self._extract_assistant_visible_text(item)
                    else:
                        message = self._extract_fragment(item)
                else:
                    role = "entry"
                    message = self._extract_fragment(item)
                if message:
                    self._append_preview_line(lines, role, self._short(message, 260))
                if max_lines is not None and len(lines) >= max_lines:
                    break
            return lines

        if isinstance(payload, dict):
            for key in ("messages", "conversation", "history", "entries", "items", "events", "turns", "chat"):
                if key in payload:
                    nested = self._collect_messages(payload.get(key), max_lines=max_lines)
                    if nested:
                        return nested

            fallback_prompt = self._extract_fragment(payload.get("prompt") if "prompt" in payload else payload.get("input"))
            fallback_response = self._extract_fragment(payload.get("response") if "response" in payload else payload.get("output"))
            lines: list[tuple[str, str]] = []
            if fallback_prompt:
                lines.append(("user", self._short(fallback_prompt, 260)))
            if fallback_response:
                lines.append(("assistant", self._short(fallback_response, 260)))
            return lines

        return []

    def _pick_recent_dialogue(self, lines: list[tuple[str, str]]) -> list[tuple[str, str]]:
        if not lines:
            return []

        last_assistant_index: int | None = None
        for idx in range(len(lines) - 1, -1, -1):
            role, message = lines[idx]
            if role == "assistant" and message:
                last_assistant_index = idx
                break

        if last_assistant_index is not None:
            picked: list[tuple[str, str]] = [lines[last_assistant_index]]
            for idx in range(last_assistant_index - 1, -1, -1):
                role, message = lines[idx]
                if role == "user" and message:
                    picked.insert(0, lines[idx])
                    break
            return picked

        for idx in range(len(lines) - 1, -1, -1):
            role, message = lines[idx]
            if role == "user" and message:
                return [lines[idx]]

        return []

    def _append_recent_dialogue_section(
        self,
        preview_lines: list[tuple[str, str]],
        all_lines: list[tuple[str, str]],
    ) -> list[tuple[str, str]]:
        if not preview_lines:
            return preview_lines

        recent = self._pick_recent_dialogue(all_lines)
        if not recent:
            return preview_lines

        # Avoid duplicate section when preview already ends with the recent turn(s).
        if len(preview_lines) >= len(recent) and preview_lines[-len(recent) :] == recent:
            return preview_lines

        merged = list(preview_lines)
        merged.append(("entry", _RECENT_DIALOGUE_DIVIDER))
        merged.extend(recent)
        return merged

    def _is_command_noise_text(self, text: str) -> bool:
        lowered = (text or "").strip().lower()
        if not lowered:
            return False
        return any(fragment in lowered for fragment in _COMMAND_NOISE_FRAGMENTS)

    def _strip_recent_dialogue_section(self, preview: str) -> str:
        lines = (preview or "").splitlines()
        for idx, line in enumerate(lines):
            if _RECENT_DIALOGUE_DIVIDER in line:
                return "\n".join(lines[:idx]).rstrip()
        return (preview or "").rstrip()

    def _extract_recent_lines_from_preview(self, preview: str) -> list[tuple[str, str]]:
        base_preview = self._strip_recent_dialogue_section(preview)
        parsed = self._parse_preview_lines(base_preview)
        dialogue = [(role, message) for role, message in parsed if role in ("user", "assistant")]
        return self._pick_recent_dialogue(dialogue)

    def _append_recent_dialogue_lines(self, preview: str, recent_lines: list[tuple[str, str]]) -> str:
        base_preview = self._strip_recent_dialogue_section(preview).rstrip()
        if not recent_lines:
            return base_preview

        rendered = [f"{role.upper()}: {message}" for role, message in recent_lines]
        parts = [base_preview, f"ENTRY: {_RECENT_DIALOGUE_DIVIDER}", *rendered]
        return "\n".join(part for part in parts if part)

    def _read_tail_text(self, path: Path, byte_limit: int) -> str:
        if byte_limit <= 0:
            return ""
        try:
            with path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                file_size = handle.tell()
                if file_size <= 0:
                    return ""
                start = max(0, file_size - byte_limit)
                handle.seek(start)
                data = handle.read(byte_limit)
        except OSError:
            return ""
        return data.decode("utf-8", errors="replace")

    def _to_int(self, value: object) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value >= 0 else None
        if isinstance(value, float):
            if value >= 0 and value.is_integer():
                return int(value)
            return None
        if isinstance(value, str):
            cleaned = value.strip().replace(",", "")
            if cleaned.isdigit():
                return int(cleaned)
        return None

    def _pick_first_int(self, payload: dict[str, object], keys: tuple[str, ...]) -> int | None:
        for key in keys:
            if key in payload:
                parsed = self._to_int(payload.get(key))
                if parsed is not None:
                    return parsed
        return None

    def _usage_pair_from_dict(self, payload: dict[str, object]) -> tuple[int | None, int | None]:
        input_tokens = self._pick_first_int(payload, _INPUT_TOKEN_KEYS)
        output_tokens = self._pick_first_int(payload, _OUTPUT_TOKEN_KEYS)
        return input_tokens, output_tokens

    def _usage_pair_from_payload(self, payload: object, depth: int = 0) -> tuple[int | None, int | None]:
        if depth > 5:
            return None, None

        if isinstance(payload, dict):
            for key in ("usage", "usage_metadata", "usageMetadata", "token_usage", "tokenUsage"):
                nested = payload.get(key)
                if isinstance(nested, dict):
                    pair = self._usage_pair_from_dict(nested)
                    if pair != (None, None):
                        return pair

            direct = self._usage_pair_from_dict(payload)
            if direct != (None, None):
                return direct

            for key in ("message", "payload", "data", "result", "response", "info", "item"):
                if key not in payload:
                    continue
                pair = self._usage_pair_from_payload(payload.get(key), depth + 1)
                if pair != (None, None):
                    return pair

        if isinstance(payload, list):
            for item in payload[:20]:
                pair = self._usage_pair_from_payload(item, depth + 1)
                if pair != (None, None):
                    return pair

        return None, None

    def _collect_usage_totals(self, payload: object, depth: int = 0) -> tuple[int | None, int | None]:
        if depth > 6:
            return None, None

        input_total = 0
        output_total = 0
        has_input = False
        has_output = False

        if isinstance(payload, dict):
            direct_input, direct_output = self._usage_pair_from_dict(payload)
            if direct_input is not None:
                input_total += direct_input
                has_input = True
            if direct_output is not None:
                output_total += direct_output
                has_output = True

            for key, value in payload.items():
                if key in ("base_instructions", "developer_instructions", "encrypted_content"):
                    continue
                child_input, child_output = self._collect_usage_totals(value, depth + 1)
                if child_input is not None:
                    input_total += child_input
                    has_input = True
                if child_output is not None:
                    output_total += child_output
                    has_output = True

        elif isinstance(payload, list):
            for item in payload[:300]:
                child_input, child_output = self._collect_usage_totals(item, depth + 1)
                if child_input is not None:
                    input_total += child_input
                    has_input = True
                if child_output is not None:
                    output_total += child_output
                    has_output = True

        return (input_total if has_input else None), (output_total if has_output else None)

    def _extract_token_count_totals(self, payload: object) -> tuple[int | None, int | None]:
        if not isinstance(payload, dict):
            return None, None

        if str(payload.get("type") or "").lower() != "event_msg":
            return None, None

        inner = payload.get("payload")
        if not isinstance(inner, dict):
            return None, None

        if str(inner.get("type") or "").lower() != "token_count":
            return None, None

        info = inner.get("info")
        if not isinstance(info, dict):
            return None, None

        total_usage = info.get("total_token_usage")
        if isinstance(total_usage, dict):
            return self._usage_pair_from_dict(total_usage)

        return None, None

    def _usage_identity(self, payload: object, depth: int = 0) -> str | None:
        if depth > 4:
            return None

        if isinstance(payload, dict):
            message = payload.get("message")
            if isinstance(message, dict):
                message_id = message.get("id")
                if isinstance(message_id, str) and message_id.strip():
                    return f"message:{message_id.strip()}"

            for key in ("messageId", "message_id", "id"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return f"{key}:{value.strip()}"

            for key in ("payload", "data", "result", "response"):
                if key not in payload:
                    continue
                nested = self._usage_identity(payload.get(key), depth + 1)
                if nested:
                    return nested

        if isinstance(payload, list):
            for item in payload[:8]:
                nested = self._usage_identity(item, depth + 1)
                if nested:
                    return nested

        return None

    def _is_user_turn_payload(self, payload: object) -> bool:
        if not isinstance(payload, dict):
            return False

        record_type = str(payload.get("type") or payload.get("record_type") or "").lower()

        if record_type == "response_item":
            inner = payload.get("payload")
            if isinstance(inner, dict) and str(inner.get("type") or "").lower() == "message":
                return self._is_user_role(str(inner.get("role") or ""))
            return False

        if record_type == "event_msg":
            return False

        if record_type == "user":
            message = payload.get("message")
            if isinstance(message, dict):
                return self._is_user_role(str(message.get("role") or "user"))
            return True

        if record_type == "message":
            return self._is_user_role(str(payload.get("role") or ""))

        message = payload.get("message")
        if isinstance(message, dict):
            role = str(message.get("role") or "")
            if self._is_user_role(role):
                return True

        return False

    def _format_stat_number(self, value: int | None) -> str:
        if value is None:
            return "-"
        return f"{value:,}"

    def _format_stats_line(self, stats: SessionStats) -> str:
        return (
            f"User turns: {stats.user_turns:,} turns | "
            f"Input: {self._format_stat_number(stats.input_tokens)} tokens | "
            f"Output: {self._format_stat_number(stats.output_tokens)} tokens"
        )

    def _plain_stats(self, raw: str) -> SessionStats:
        user_turns = 0
        for line in raw.splitlines():
            if re.match(r"^\s*(user|human|prompt)\s*[:\uff1a]", line.strip(), re.IGNORECASE):
                user_turns += 1
        return SessionStats(user_turns=user_turns)

    def _json_stats(self, raw: str) -> SessionStats:
        try:
            payload = json.loads(raw)
        except Exception:
            return self._plain_stats(raw)

        messages = self._collect_messages(payload)
        user_turns = sum(1 for role, _message in messages if self._is_user_role(role))

        input_tokens, output_tokens = self._collect_usage_totals(payload)
        return SessionStats(
            user_turns=user_turns,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def _jsonl_stats(self, raw: str) -> SessionStats:
        user_turns = 0

        input_acc = 0
        output_acc = 0
        has_input = False
        has_output = False

        total_input: int | None = None
        total_output: int | None = None

        seen_usage_keys: set[str] = set()

        for raw_line in raw.splitlines():
            text_line = raw_line.strip()
            if not text_line:
                continue

            try:
                payload = json.loads(text_line)
            except Exception:
                continue

            if self._is_user_turn_payload(payload):
                user_turns += 1

            token_count_input, token_count_output = self._extract_token_count_totals(payload)
            if token_count_input is not None:
                total_input = max(total_input or 0, token_count_input)
            if token_count_output is not None:
                total_output = max(total_output or 0, token_count_output)

            if token_count_input is not None or token_count_output is not None:
                continue

            usage_input, usage_output = self._usage_pair_from_payload(payload)
            if usage_input is None and usage_output is None:
                continue

            usage_key = self._usage_identity(payload)
            if usage_key and usage_key in seen_usage_keys:
                continue
            if usage_key:
                seen_usage_keys.add(usage_key)

            if usage_input is not None:
                input_acc += usage_input
                has_input = True
            if usage_output is not None:
                output_acc += usage_output
                has_output = True

        final_input = total_input if total_input is not None else (input_acc if has_input else None)
        final_output = total_output if total_output is not None else (output_acc if has_output else None)

        return SessionStats(
            user_turns=user_turns,
            input_tokens=final_input,
            output_tokens=final_output,
        )

    def _plain_preview(self, raw: str) -> tuple[str, str]:
        lines = [line.rstrip() for line in raw.splitlines() if line.strip()]
        summary = self._short(lines[0] if lines else "No description available.", _SUMMARY_MAX_CHARS)
        dialogue_lines: list[tuple[str, str]] = []
        for line in lines:
            match = _DIALOGUE_LINE_RE.match(line)
            if not match:
                continue
            raw_role = match.group(1)
            role = self._normalize_preview_role(raw_role)
            if not role:
                continue
            message = self._short(self._extract_ide_request_text(match.group(2)), 260)
            if not message:
                continue
            self._append_preview_line(dialogue_lines, role, message)

        if dialogue_lines:
            preview_head = dialogue_lines[:_PREVIEW_LINE_LIMIT]
            preview_lines = self._append_recent_dialogue_section(preview_head, dialogue_lines)
            preview_text = [f"{role.upper()}: {message}" for role, message in preview_lines]
            picked = self._pick_summary(dialogue_lines)
            return self._short(picked or summary, _SUMMARY_MAX_CHARS), "\n".join(preview_text)

        return summary or "No description available.", _NO_DIALOGUE_PREVIEW

    def _json_preview(
        self,
        raw: str,
        prefer_first_user: bool = False,
        first_user_sentence: bool = False,
    ) -> tuple[str, str]:
        try:
            payload = json.loads(raw)
        except Exception:
            return self._plain_preview(raw)

        manual_summary = self._extract_marked_description(payload)

        messages = self._collect_messages(payload, max_lines=None)
        if messages:
            first_user_summary = self._pick_first_user_message(
                messages,
                use_first_sentence=first_user_sentence,
            )
            summary = manual_summary or (first_user_summary if prefer_first_user and first_user_summary else self._pick_summary(messages))
            preview_head = messages[:_PREVIEW_LINE_LIMIT]
            preview_lines = self._append_recent_dialogue_section(preview_head, messages)
            preview_text = [f"{role.upper()}: {message}" for role, message in preview_lines]
            return self._short(summary, _SUMMARY_MAX_CHARS), "\n".join(preview_text)

        if isinstance(payload, dict):
            if manual_summary:
                summary = manual_summary
            else:
                for key in ("summary", "description", "title", "name"):
                    value = payload.get(key)
                    if isinstance(value, str) and value.strip():
                        summary = self._short(value, _SUMMARY_MAX_CHARS)
                        break
                else:
                    summary = self._short(self._extract_fragment(payload), _SUMMARY_MAX_CHARS)
        else:
            summary = manual_summary or self._short(self._extract_fragment(payload), _SUMMARY_MAX_CHARS)

        return summary or "No description available.", _NO_DIALOGUE_PREVIEW

    def _extract_jsonl_record(self, payload: object) -> tuple[str, str] | None:
        if not isinstance(payload, dict):
            return None

        record_type = str(payload.get("type") or "").lower()
        subtype = str(payload.get("subtype") or "").lower()
        if record_type in ("turn_context", "session_meta", "compacted"):
            return None
        if subtype == "local_command":
            return None
        if payload.get("isMeta") is True and record_type in ("user", "system"):
            return None

        content = payload.get("payload")

        if isinstance(content, dict):
            payload_type = str(content.get("type") or "").lower()

            if record_type == "event_msg":
                if payload_type == "user_message":
                    text = self._extract_fragment(content.get("message") or content.get("content") or content.get("text"))
                    if text and not self._looks_noise_text(text) and not self._is_command_noise_text(text):
                        return "user", text
                    return None

                if payload_type == "agent_message":
                    # Codex streams many progress updates here; final answer is in response_item.message.
                    return None

                return None

            if record_type == "response_item":
                if payload_type == "message":
                    role = str(content.get("role") or "assistant").lower()
                    if self._is_assistant_role(role):
                        phase = str(content.get("phase") or "").lower()
                        if phase in {"commentary", "analysis", "thinking"}:
                            return None
                        text = self._extract_assistant_visible_text(content.get("content"))
                        if not text:
                            text = self._extract_assistant_visible_text(
                                content.get("message") or content.get("text") or content
                            )
                    else:
                        text = self._extract_fragment(content.get("content"))
                        if not text:
                            text = self._extract_fragment(content.get("message") or content.get("text") or content)
                    if text and not self._looks_noise_text(text) and not self._is_command_noise_text(text):
                        return role, text
                    return None

                return None

            role = self._message_role(content)
            if self._is_assistant_role(role):
                text = self._extract_assistant_visible_text(content)
            else:
                text = self._extract_fragment(content)
            if text and not self._looks_noise_text(text) and not self._is_command_noise_text(text):
                return role, text
            return None

        role = self._message_role(payload)
        if self._is_assistant_role(role):
            text = self._extract_assistant_visible_text(payload)
        else:
            text = self._extract_fragment(payload)
        if text and not self._looks_noise_text(text) and not self._is_command_noise_text(text):
            return role, text
        return None

    def _jsonl_preview(
        self,
        raw: str,
        prefer_first_user: bool = False,
        first_user_sentence: bool = False,
    ) -> tuple[str, str]:
        lines: list[tuple[str, str]] = []
        manual_summary: str | None = None
        first_user_summary: str | None = None

        for raw_line in raw.splitlines():
            text_line = raw_line.strip()
            if not text_line:
                continue

            try:
                payload = json.loads(text_line)
            except Exception:
                snippet = self._short(text_line, 260)
                if snippet and not self._looks_noise_text(snippet):
                    self._append_preview_line(lines, "entry", snippet)
                continue

            if manual_summary is None:
                manual_summary = self._extract_marked_description(payload)

            extracted = self._extract_jsonl_record(payload)
            if extracted is None:
                continue

            role, message = extracted
            if not message:
                continue

            message_short = self._short(message, 260)
            if self._append_preview_line(lines, role, message_short):
                if first_user_summary is None and self._is_user_role(role):
                    source = self._first_sentence(message) if first_user_sentence else message
                    candidate = self._short(source, _SUMMARY_MAX_CHARS)
                    if candidate and not self._looks_noise_text(candidate):
                        first_user_summary = candidate

        if not lines:
            summary, _ = self._plain_preview(raw)
            if manual_summary:
                summary = self._short(manual_summary, _SUMMARY_MAX_CHARS)
            return summary, _NO_DIALOGUE_PREVIEW

        summary = manual_summary or (first_user_summary if prefer_first_user and first_user_summary else self._pick_summary(lines))
        preview_head = lines[:_PREVIEW_LINE_LIMIT]
        preview_lines = self._append_recent_dialogue_section(preview_head, lines)
        preview_text = [f"{role.upper()}: {message}" for role, message in preview_lines]
        return self._short(summary, _SUMMARY_MAX_CHARS), "\n".join(preview_text)

    def _provider_prefers_first_user_summary(self, provider: ProviderName) -> bool:
        return provider in (ProviderName.CODEX, ProviderName.GEMINI)

    def _provider_prefers_first_user_sentence(self, provider: ProviderName) -> bool:
        return provider == ProviderName.GEMINI

    def _build_session_context(self, session: SessionRecord) -> tuple[str, str, SessionStats]:
        try:
            with session.path.open("rb") as handle:
                raw_bytes = handle.read(_SESSION_READ_BYTES + 1)
        except OSError as exc:
            return "Unable to read session file", f"Read error: {exc}", SessionStats()

        truncated = len(raw_bytes) > _SESSION_READ_BYTES
        if truncated:
            raw_bytes = raw_bytes[:_SESSION_READ_BYTES]

        raw_text = raw_bytes.decode("utf-8", errors="replace")
        suffix = session.path.suffix.lower()
        prefer_first_user = self._provider_prefers_first_user_summary(session.provider)
        first_user_sentence = self._provider_prefers_first_user_sentence(session.provider)
        recent_source_text = raw_text
        if truncated:
            # Recent dialogue should come from the tail, not the truncated head.
            tail_text = self._read_tail_text(session.path, _SESSION_RECENT_READ_BYTES)
            if tail_text:
                recent_source_text = tail_text

        if suffix == ".jsonl":
            summary, preview = self._jsonl_preview(
                raw_text,
                prefer_first_user=prefer_first_user,
                first_user_sentence=first_user_sentence,
            )
            stats = self._jsonl_stats(raw_text)
        elif suffix == ".json":
            summary, preview = self._json_preview(
                raw_text,
                prefer_first_user=prefer_first_user,
                first_user_sentence=first_user_sentence,
            )
            stats = self._json_stats(raw_text)
        else:
            summary, preview = self._plain_preview(raw_text)
            stats = self._plain_stats(raw_text)

        base_preview = self._strip_recent_dialogue_section(preview)
        if truncated:
            base_preview = f"{base_preview}\n\n[Preview truncated to first {_SESSION_READ_BYTES} bytes]"

        if suffix == ".jsonl":
            _, recent_preview = self._jsonl_preview(
                recent_source_text,
                prefer_first_user=prefer_first_user,
                first_user_sentence=first_user_sentence,
            )
        elif suffix == ".json":
            _, recent_preview = self._json_preview(
                recent_source_text,
                prefer_first_user=prefer_first_user,
                first_user_sentence=first_user_sentence,
            )
        else:
            _, recent_preview = self._plain_preview(recent_source_text)

        recent_lines = self._extract_recent_lines_from_preview(recent_preview)
        has_recent_assistant = any(role == "assistant" for role, _message in recent_lines)
        has_recent_user = any(role == "user" for role, _message in recent_lines)
        if suffix == ".jsonl" and truncated and (not has_recent_assistant or not has_recent_user):
            # Large Codex/Claude logs may end with commentary/tool chatter; fallback to full file for last completed round.
            try:
                full_text = session.path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                full_text = ""
            if full_text:
                _, full_recent_preview = self._jsonl_preview(
                    full_text,
                    prefer_first_user=prefer_first_user,
                    first_user_sentence=first_user_sentence,
                )
                full_recent_lines = self._extract_recent_lines_from_preview(full_recent_preview)
                if full_recent_lines:
                    recent_lines = full_recent_lines

        preview = self._append_recent_dialogue_lines(base_preview, recent_lines)

        return summary or "No description available.", preview or "(Empty file)", stats

    def _build_session_summary(self, session: SessionRecord) -> str:
        try:
            with session.path.open("rb") as handle:
                raw_bytes = handle.read(_SESSION_READ_BYTES + 1)
        except OSError as exc:
            return f"Unable to read session file: {exc}"

        if len(raw_bytes) > _SESSION_READ_BYTES:
            raw_bytes = raw_bytes[:_SESSION_READ_BYTES]

        raw_text = raw_bytes.decode("utf-8", errors="replace")
        suffix = session.path.suffix.lower()
        prefer_first_user = self._provider_prefers_first_user_summary(session.provider)
        first_user_sentence = self._provider_prefers_first_user_sentence(session.provider)

        if suffix == ".jsonl":
            summary, _ = self._jsonl_preview(
                raw_text,
                prefer_first_user=prefer_first_user,
                first_user_sentence=first_user_sentence,
            )
        elif suffix == ".json":
            summary, _ = self._json_preview(
                raw_text,
                prefer_first_user=prefer_first_user,
                first_user_sentence=first_user_sentence,
            )
        else:
            summary, _ = self._plain_preview(raw_text)

        return summary or "No description available."

    def _session_list_summary(self, session: SessionRecord) -> str:
        custom_summary = self.custom_descriptions.get(session.id)
        if custom_summary:
            self.session_summaries[session.id] = custom_summary
            return custom_summary

        cached_summary = self.session_summaries.get(session.id)
        if cached_summary:
            return cached_summary

        summary = self._build_session_summary(session)
        self.session_summaries[session.id] = summary
        return summary

    def _set_description_fields(
        self,
        payload: dict[str, object],
        description: str,
        create_if_missing: bool = False,
        preferred_key: str = "summary",
    ) -> bool:
        for key in ("summary", "description", "title", "name"):
            if key in payload:
                payload[key] = description
                payload[_DESCRIPTION_MARKER_KEY] = description
                return True

        if create_if_missing:
            payload[preferred_key] = description
            payload[_DESCRIPTION_MARKER_KEY] = description
            return True

        return False

    def _apply_description_to_jsonl_record(self, payload: dict[str, object], description: str) -> bool:
        record_type = str(payload.get("type") or payload.get("record_type") or "").lower()

        if record_type == "summary":
            payload["summary"] = description
            payload["updated_by"] = _DESCRIPTION_MARKER_SOURCE
            payload[_DESCRIPTION_MARKER_KEY] = description
            return True

        if self._set_description_fields(payload, description, create_if_missing=False):
            return True

        content = payload.get("payload")
        if isinstance(content, dict):
            if self._set_description_fields(
                content,
                description,
                create_if_missing=(record_type == "session_meta"),
                preferred_key="title",
            ):
                return True

        for key in ("message", "metadata", "meta", "session", "data"):
            nested = payload.get(key)
            if isinstance(nested, dict):
                if self._set_description_fields(nested, description, create_if_missing=False):
                    return True

        return False

    def _rewrite_json_with_description(self, raw: str, description: str) -> tuple[str | None, str | None]:
        try:
            payload = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            return None, f"Invalid JSON: {exc}"

        if not isinstance(payload, dict):
            return None, "JSON root is not an object"

        self._set_description_fields(payload, description, create_if_missing=True, preferred_key="summary")
        payload[_DESCRIPTION_MARKER_KEY] = description

        rewritten = json.dumps(payload, ensure_ascii=False, indent=2)
        if raw.endswith("\n") and not rewritten.endswith("\n"):
            rewritten += "\n"
        return rewritten, None

    def _rewrite_jsonl_with_description(self, raw: str, description: str) -> tuple[str | None, str | None]:
        newline = "\r\n" if "\r\n" in raw else "\n"
        has_trailing_newline = raw.endswith("\n")

        lines = raw.splitlines()
        first_record_index: int | None = None
        first_record: dict[str, object] | None = None

        for idx, raw_line in enumerate(lines):
            stripped = raw_line.strip()
            if not stripped:
                continue

            try:
                payload = json.loads(stripped)
            except Exception:
                continue

            if isinstance(payload, dict) and first_record is None:
                first_record_index = idx
                first_record = payload

            if not isinstance(payload, dict):
                continue

            if self._apply_description_to_jsonl_record(payload, description):
                lines[idx] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                rewritten = newline.join(lines)
                if has_trailing_newline and not rewritten.endswith(newline):
                    rewritten += newline
                return rewritten, None

        if first_record is not None and first_record_index is not None:
            record_type = str(first_record.get("type") or first_record.get("record_type") or "").lower()
            content = first_record.get("payload")
            if record_type == "session_meta" and isinstance(content, dict):
                self._set_description_fields(content, description, create_if_missing=True, preferred_key="title")
            else:
                self._set_description_fields(first_record, description, create_if_missing=True, preferred_key="summary")
            first_record[_DESCRIPTION_MARKER_KEY] = description
            lines[first_record_index] = json.dumps(first_record, ensure_ascii=False, separators=(",", ":"))
            rewritten = newline.join(lines)
            if has_trailing_newline and not rewritten.endswith(newline):
                rewritten += newline
            return rewritten, None

        fallback = {
            "type": "summary",
            "summary": description,
            "updated_by": _DESCRIPTION_MARKER_SOURCE,
            _DESCRIPTION_MARKER_KEY: description,
        }
        rewritten = json.dumps(fallback, ensure_ascii=False, separators=(",", ":"))
        if raw:
            rewritten = f"{rewritten}{newline}{raw}"
        if has_trailing_newline and not rewritten.endswith(newline):
            rewritten += newline
        return rewritten, None

    def _persist_description_to_session_file(self, session: SessionRecord, description: str) -> tuple[bool, str]:
        suffix = session.path.suffix.lower()
        if suffix not in (".json", ".jsonl"):
            return False, f"Unsupported format: {suffix or 'unknown'}"

        try:
            raw = session.path.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            return False, f"Read failed: {exc}"

        if suffix == ".json":
            rewritten, error = self._rewrite_json_with_description(raw, description)
        else:
            rewritten, error = self._rewrite_jsonl_with_description(raw, description)

        if rewritten is None:
            return False, error or "Rewrite failed"

        try:
            session.path.write_text(rewritten, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            return False, f"Write failed: {exc}"

        if session.provider == ProviderName.CLAUDE_CODE:
            mtime_bumped, mtime_reason = self._bump_file_mtime(session.path)
            if not mtime_bumped:
                _runtime_log(f"description_sync:mtime_skip session={session.id} reason={mtime_reason}")

            title_synced, title_reason = self._sync_claude_custom_title_record(session, description)
            index_synced, index_reason = self._sync_claude_sessions_index(session, description)
            history_synced, history_reason = self._sync_claude_history_display(session, description)

            if title_synced and index_synced and history_synced:
                return True, "saved+title+index+history"
            if title_synced and index_synced:
                _runtime_log(f"description_sync:history_skip session={session.id} reason={history_reason}")
                return True, f"saved+title+index; history not updated: {history_reason}"
            if title_synced and history_synced:
                _runtime_log(f"description_sync:index_skip session={session.id} reason={index_reason}")
                return True, f"saved+title+history; index not updated: {index_reason}"
            if index_synced and history_synced:
                _runtime_log(f"description_sync:title_skip session={session.id} reason={title_reason}")
                return True, f"saved+index+history; custom-title not updated: {title_reason}"
            if title_synced:
                _runtime_log(f"description_sync:index_skip session={session.id} reason={index_reason}")
                _runtime_log(f"description_sync:history_skip session={session.id} reason={history_reason}")
                return True, f"saved+title; index not updated: {index_reason}; history not updated: {history_reason}"
            if index_synced:
                _runtime_log(f"description_sync:title_skip session={session.id} reason={title_reason}")
                _runtime_log(f"description_sync:history_skip session={session.id} reason={history_reason}")
                return True, f"saved+index; custom-title not updated: {title_reason}; history not updated: {history_reason}"
            if history_synced:
                _runtime_log(f"description_sync:title_skip session={session.id} reason={title_reason}")
                _runtime_log(f"description_sync:index_skip session={session.id} reason={index_reason}")
                return True, f"saved+history; custom-title not updated: {title_reason}; index not updated: {index_reason}"

            _runtime_log(f"description_sync:title_skip session={session.id} reason={title_reason}")
            _runtime_log(f"description_sync:index_skip session={session.id} reason={index_reason}")
            _runtime_log(f"description_sync:history_skip session={session.id} reason={history_reason}")
            return (
                True,
                "saved; custom-title not updated: "
                f"{title_reason}; index not updated: {index_reason}; history not updated: {history_reason}",
            )

        return True, "saved"

    def _bump_file_mtime(self, path: Path, min_step_seconds: float = 2.0) -> tuple[bool, str]:
        try:
            stat = path.stat()
            now = time.time()
            target = max(now, stat.st_mtime + min_step_seconds)
            os.utime(path, (target, target))
            return True, "updated"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def _sync_claude_custom_title_record(self, session: SessionRecord, description: str) -> tuple[bool, str]:
        if session.path.suffix.lower() != ".jsonl":
            return False, "unsupported format for custom-title"

        raw: str | None = None
        read_error: Exception | None = None
        for _ in range(3):
            try:
                raw = session.path.read_text(encoding="utf-8")
                break
            except Exception as exc:  # noqa: BLE001
                read_error = exc
                time.sleep(0.08)
        if raw is None:
            return False, f"session read failed: {read_error}"

        newline = "\r\n" if "\r\n" in raw else "\n"
        lines = raw.splitlines()
        session_uuid = session.path.stem.strip()
        updated = False

        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            if str(payload.get("type") or "").strip().lower() != "custom-title":
                continue

            sid = str(payload.get("sessionId") or "").strip()
            if sid and sid != session_uuid:
                continue

            payload["type"] = "custom-title"
            payload["customTitle"] = description
            if session_uuid:
                payload["sessionId"] = session_uuid
            lines[idx] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            updated = True
            break

        if not updated:
            new_payload = {
                "type": "custom-title",
                "customTitle": description,
            }
            if session_uuid:
                new_payload["sessionId"] = session_uuid
            lines.append(json.dumps(new_payload, ensure_ascii=False, separators=(",", ":")))

        rewritten = newline.join(lines)
        if raw.endswith("\n") and not rewritten.endswith(newline):
            rewritten += newline

        write_error: Exception | None = None
        for _ in range(3):
            try:
                session.path.write_text(rewritten, encoding="utf-8")
                mtime_bumped, mtime_reason = self._bump_file_mtime(session.path)
                if not mtime_bumped:
                    _runtime_log(f"description_sync:custom_title_mtime_skip session={session.id} reason={mtime_reason}")
                return True, "updated"
            except Exception as exc:  # noqa: BLE001
                write_error = exc
                time.sleep(0.08)

        return False, f"session write failed: {write_error}"

    def _sync_claude_sessions_index(self, session: SessionRecord, description: str) -> tuple[bool, str]:
        index_path = session.path.parent / "sessions-index.json"
        if not index_path.exists():
            fallback_path = session.root / "sessions-index.json"
            if fallback_path.exists():
                index_path = fallback_path
            else:
                return False, "sessions-index.json not found"
        _runtime_log(f"description_sync:index_path session={session.id} path={index_path}")

        raw: str | None = None
        read_error: Exception | None = None
        for _ in range(3):
            try:
                raw = index_path.read_text(encoding="utf-8")
                break
            except Exception as exc:  # noqa: BLE001
                read_error = exc
                time.sleep(0.08)
        if raw is None:
            return False, f"index read failed: {read_error}"

        try:
            payload = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            return False, f"index parse failed: {exc}"

        if not isinstance(payload, dict):
            return False, "index root is not an object"

        entries = payload.get("entries")
        if not isinstance(entries, list):
            return False, "index entries missing"

        session_uuid = session.path.stem.strip()
        normalized_path = str(session.path).replace("/", "\\").casefold()
        updated = False

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            entry_sid = str(entry.get("sessionId") or "").strip()
            entry_path = str(entry.get("fullPath") or "").strip().replace("/", "\\").casefold()
            if not ((session_uuid and entry_sid == session_uuid) or (entry_path and entry_path == normalized_path)):
                continue

            entry["firstPrompt"] = description
            entry["customTitle"] = description
            try:
                entry["fileMtime"] = int(session.path.stat().st_mtime * 1000)
            except OSError:
                pass
            entry["modified"] = f"{datetime.utcnow().isoformat(timespec='milliseconds')}Z"
            updated = True
            break

        if not updated:
            return False, "target entry not found"

        rewritten = json.dumps(payload, ensure_ascii=False, indent=2)
        if raw.endswith("\n") and not rewritten.endswith("\n"):
            rewritten += "\n"

        write_error: Exception | None = None
        for _ in range(3):
            try:
                index_path.write_text(rewritten, encoding="utf-8")
                return True, "updated"
            except Exception as exc:  # noqa: BLE001
                write_error = exc
                time.sleep(0.08)

        return False, f"index write failed: {write_error}"

    def _sync_claude_history_display(self, session: SessionRecord, description: str) -> tuple[bool, str]:
        history_path = Path.home() / ".claude" / "history.jsonl"
        if not history_path.exists():
            return False, "history.jsonl not found"
        _runtime_log(f"description_sync:history_path session={session.id} path={history_path}")

        raw: str | None = None
        read_error: Exception | None = None
        for _ in range(3):
            try:
                raw = history_path.read_text(encoding="utf-8")
                break
            except Exception as exc:  # noqa: BLE001
                read_error = exc
                time.sleep(0.08)
        if raw is None:
            return False, f"history read failed: {read_error}"

        lines = raw.splitlines()
        if not lines:
            return False, "history.jsonl is empty"

        session_uuid = session.path.stem.strip()
        all_session_indices: list[int] = []
        visible_indices: list[int] = []
        parsed_line_cache: dict[int, dict[str, object]] = {}

        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue

            try:
                payload = json.loads(stripped)
            except Exception:
                continue

            if not isinstance(payload, dict):
                continue
            parsed_line_cache[idx] = payload

            sid = str(payload.get("sessionId") or "").strip()
            if not session_uuid or sid != session_uuid:
                continue

            all_session_indices.append(idx)
            display_text = payload.get("display")
            if isinstance(display_text, str):
                trimmed = display_text.strip()
                if trimmed and not trimmed.startswith("/"):
                    visible_indices.append(idx)

        target_indices = visible_indices if visible_indices else all_session_indices
        if not target_indices:
            return False, "target entry not found"
        updated_count = 0
        for idx in target_indices:
            chosen_payload = parsed_line_cache.get(idx)
            if chosen_payload is None:
                continue
            chosen_payload["display"] = description
            lines[idx] = json.dumps(chosen_payload, ensure_ascii=False, separators=(",", ":"))
            updated_count += 1
        if updated_count == 0:
            return False, "target payload missing"

        newline = "\r\n" if "\r\n" in raw else "\n"
        rewritten = newline.join(lines)
        if raw.endswith("\n") and not rewritten.endswith(newline):
            rewritten += newline

        write_error: Exception | None = None
        for _ in range(3):
            try:
                history_path.write_text(rewritten, encoding="utf-8")
                return True, f"updated:{updated_count}"
            except Exception as exc:  # noqa: BLE001
                write_error = exc
                time.sleep(0.08)

        return False, f"history write failed: {write_error}"

    def _description_store_path(self) -> Path:
        return self.config.app_home / _DESCRIPTION_STORE_FILE

    def _load_custom_descriptions(self) -> dict[str, str]:
        path = self._description_store_path()
        if not path.exists():
            return {}

        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            _runtime_log(f"description_load:error {exc}")
            return {}

        if not isinstance(payload, dict):
            return {}

        cleaned: dict[str, str] = {}
        for raw_id, raw_text in payload.items():
            session_id = str(raw_id).strip()
            if not session_id:
                continue
            if isinstance(raw_text, str):
                text = raw_text.strip()
            else:
                text = str(raw_text).strip()
            if text:
                cleaned[session_id] = text

        return cleaned

    def _save_custom_descriptions(self) -> None:
        path = self._description_store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.custom_descriptions, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _get_session_context(self, session: SessionRecord) -> tuple[str, str, SessionStats]:
        cached_summary = self.session_summaries.get(session.id)
        cached_preview = self.session_previews.get(session.id)
        cached_stats = self.session_stats.get(session.id)
        custom_summary = self.custom_descriptions.get(session.id)

        if cached_summary is not None and cached_preview is not None and cached_stats is not None:
            if custom_summary:
                if cached_summary != custom_summary:
                    self.session_summaries[session.id] = custom_summary
                return custom_summary, cached_preview, cached_stats
            return cached_summary, cached_preview, cached_stats

        summary, preview, stats = self._build_session_context(session)
        if custom_summary:
            summary = custom_summary

        self.session_summaries[session.id] = summary
        self.session_previews[session.id] = preview
        self.session_stats[session.id] = stats
        return summary, preview, stats

    def _selected_provider_set(self) -> set[ProviderName]:
        raw = (self.provider_select.value or "").strip()
        if not raw:
            return set()
        try:
            return {ProviderName(raw)}
        except ValueError:
            return set()

    def _refresh_archive_scope_controls(self) -> None:
        options = [
            (ArchiveScope.ACTIVE, "Active"),
            (ArchiveScope.ARCHIVED, "Archived"),
            (ArchiveScope.ALL, "All"),
        ]
        controls: list[ft.Control] = []
        for scope, label in options:
            selected = self.archive_scope == scope
            style = ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=999),
                side=ft.BorderSide(1, self.accent if selected else "#CCD8E4"),
                color="#FFFFFF" if selected else "#35516C",
                bgcolor=self.button_bg_accent if selected else self.button_bg_soft,
                overlay_color=self.button_overlay_solid if selected else self.button_overlay_soft,
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            )
            controls.append(
                ft.OutlinedButton(
                    label,
                    on_click=lambda e, s=scope: self._on_archive_scope_select(s),
                    style=style,
                )
            )
        self.archive_scope_row.controls = controls

    def _selected_archive_scope(self) -> ArchiveScope:
        return self.archive_scope

    def _on_archive_scope_select(self, scope: ArchiveScope) -> None:
        if self.archive_scope == scope:
            return
        self.archive_scope = scope
        self._refresh_archive_scope_controls()
        self.current_page = 0
        self._apply_filters()

    def _toggle_loading(self, visible: bool, message: str | None = None) -> None:
        self.loading_overlay.visible = visible

        if self.rescan_button is not None:
            self.rescan_button.disabled = visible

        if visible:
            self.status_text.value = message or "Scanning..."

        self._refresh_delete_button_state()
        self.page.update()


    def _show_snack(self, message: str, error: bool = False) -> None:
        self.page.snack_bar = ft.SnackBar(
            ft.Text(message, color="#FFFFFF"),
            bgcolor="#B33A3A" if error else "#1B7A4E",
            open=True,
        )
        self.page.update()

    async def _scan_sessions_async(self, initial: bool = False) -> None:
        if self.scan_in_progress:
            _runtime_log("scan:skip already running")
            return

        _runtime_log(f"scan:start initial={initial}")
        self.scan_in_progress = True
        loading_started = time.perf_counter()
        self._toggle_loading(True, "Scanning...")

        try:
            try:
                sessions, stats = await asyncio.wait_for(
                    asyncio.to_thread(scan_sessions, self.config),
                    timeout=_SCAN_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                _runtime_log("scan:timeout")
                remaining = _SCAN_MIN_LOADING_SECONDS - (time.perf_counter() - loading_started)
                if remaining > 0:
                    await asyncio.sleep(remaining)
                self._show_snack(
                    f"Scan timed out after {_SCAN_TIMEOUT_SECONDS}s. Check config roots and retry.",
                    error=True,
                )
                return
            except Exception as exc:  # noqa: BLE001
                _runtime_log(f"scan:error {exc}")
                remaining = _SCAN_MIN_LOADING_SECONDS - (time.perf_counter() - loading_started)
                if remaining > 0:
                    await asyncio.sleep(remaining)
                self._show_snack(f"Scan failed: {exc}", error=True)
                return

            _runtime_log(f"scan:ok sessions={len(sessions)} files={stats.scanned_files}")
            self.all_sessions = sessions
            self.scan_stats = stats
            self.session_lookup = {item.id: item for item in self.all_sessions}
            self.selected_ids = {sid for sid in self.selected_ids if sid in self.session_lookup}

            active_ids = set(self.session_lookup)
            self.session_summaries = {sid: value for sid, value in self.session_summaries.items() if sid in active_ids}
            self.session_previews = {sid: value for sid, value in self.session_previews.items() if sid in active_ids}
            self.session_stats = {sid: value for sid, value in self.session_stats.items() if sid in active_ids}

            self._apply_filters(update_page=False)

            now_label = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.status_text.value = f"Scanned at {now_label} | files {stats.scanned_files}"

            if initial and self.created_config:
                self._show_snack(f"Created default config at {self.config.config_path}")

            remaining = _SCAN_MIN_LOADING_SECONDS - (time.perf_counter() - loading_started)
            if remaining > 0:
                await asyncio.sleep(remaining)
        finally:
            self._toggle_loading(False)
            self.scan_in_progress = False
            _runtime_log("scan:done")

    def _apply_filters(self, update_page: bool = True) -> None:
        provider_set = self._selected_provider_set()
        if not provider_set:
            self.filtered_sessions = []
            try:
                self._render_sessions()
                self._update_metrics()
            except Exception as exc:  # noqa: BLE001
                self._toggle_loading(False)
                self.status_text.value = f"Render failed: {exc}"
                self._show_snack(f"Render failed: {exc}", error=True)
                return
            if update_page:
                self.page.update()
            return

        try:
            before_date = self._parse_optional_date("Before", self.before_input.value)
            after_date = self._parse_optional_date("After", self.after_input.value)
        except ValueError as exc:
            self._show_snack(str(exc), error=True)
            return

        keyword = (self.keyword_input.value or "").strip() or None
        archive_scope = self._selected_archive_scope()

        self.filtered_sessions = filter_sessions(
            self.all_sessions,
            providers=provider_set,
            keyword=None,
            before=before_date,
            after=after_date,
            archive_scope=archive_scope,
        )
        if keyword:
            keyword_norm = keyword.casefold()
            self.filtered_sessions = [
                session
                for session in self.filtered_sessions
                if self._session_matches_keyword(session, keyword_norm)
            ]
        self._sort_filtered_sessions()
        self.current_page = 0

        try:
            self._render_sessions()
            self._update_metrics()
        except Exception as exc:  # noqa: BLE001
            self._toggle_loading(False)
            self.status_text.value = f"Render failed: {exc}"
            self._show_snack(f"Render failed: {exc}", error=True)
            return

        if update_page:
            self.page.update()

    def _session_matches_keyword(self, session: SessionRecord, keyword_norm: str) -> bool:
        summary = self._session_list_summary(session)
        if keyword_norm in (summary or "").casefold():
            return True

        fallback_haystack = f"{session.title} {session.path}".casefold()
        return keyword_norm in fallback_haystack

    def _sort_filtered_sessions(self) -> None:
        sort_value = (self.sort_select.value or "").strip()
        if sort_value == "time_asc":
            self.filtered_sessions.sort(key=lambda item: (item.modified_at, item.size_bytes, item.title.lower(), item.id))
            return
        if sort_value == "size_desc":
            self.filtered_sessions.sort(
                key=lambda item: (item.size_bytes, item.modified_at, item.title.lower(), item.id),
                reverse=True,
            )
            return
        if sort_value == "size_asc":
            self.filtered_sessions.sort(key=lambda item: (item.size_bytes, item.modified_at, item.title.lower(), item.id))
            return

        if sort_value != "time_desc":
            self.sort_select.value = "time_desc"
        self.filtered_sessions.sort(
            key=lambda item: (item.modified_at, item.size_bytes, item.title.lower(), item.id),
            reverse=True,
        )

    def _selected_session_count(self) -> int:
        return sum(1 for sid in self.selected_ids if sid in self.session_lookup)

    def _selected_archived_count(self) -> int:
        return sum(1 for sid in self.selected_ids if sid in self.session_lookup and self.session_lookup[sid].is_archived)

    def _refresh_delete_button_state(self) -> None:
        if self.delete_button is None:
            return
        self.delete_button.disabled = self.loading_overlay.visible or self._selected_session_count() == 0

    def _update_metrics(self) -> None:
        self.metric_total.value = str(len(self.all_sessions))
        self.metric_active.value = str(sum(1 for session in self.all_sessions if not session.is_archived))
        self.metric_archived.value = str(sum(1 for session in self.all_sessions if session.is_archived))
        self.metric_filtered.value = str(len(self.filtered_sessions))

        selected_visible = [sid for sid in self.selected_ids if sid in self.session_lookup]
        self.metric_selected.value = str(len(selected_visible))

        filtered_size = sum(item.size_bytes for item in self.filtered_sessions)
        self.metric_size.value = human_size(filtered_size)
        self.metric_roots.value = f"{self.scan_stats.existing_roots}/{self.scan_stats.scanned_roots}"
        self._refresh_delete_button_state()

    def _render_sessions(self) -> None:
        self.visible_session_cards = {}
        self.visible_session_checkboxes = {}
        self.session_column.controls.clear()

        if not self.filtered_sessions:
            empty_message = "No sessions matched current filters."
            archive_scope = self._selected_archive_scope()
            if archive_scope == ArchiveScope.ACTIVE:
                empty_message = "No active sessions matched current filters."
            elif archive_scope == ArchiveScope.ARCHIVED:
                empty_message = "No archived sessions matched current filters."
            self.session_column.controls.append(
                ft.Container(
                    padding=18,
                    border_radius=12,
                    bgcolor="#F5F8FA",
                    border=ft.border.all(1, "#D8E2EA"),
                    content=ft.Text(empty_message, size=13, color="#51657B"),
                )
            )
            self.prev_page_button.disabled = True
            self.next_page_button.disabled = True
            self.page_text.value = "1/1 | 0"
            self._clear_detail()
            return

        try:
            page_size = self._parse_limit()
        except ValueError as exc:
            self._show_snack(str(exc), error=True)
            page_size = _PAGE_SIZE_DEFAULT

        total = len(self.filtered_sessions)
        total_pages = max(1, (total + page_size - 1) // page_size)

        if self.current_page < 0:
            self.current_page = 0
        if self.current_page >= total_pages:
            self.current_page = total_pages - 1

        start = self.current_page * page_size
        end = min(start + page_size, total)

        for session in self.filtered_sessions[start:end]:
            self.session_column.controls.append(self._build_session_card(session))

        self.page_text.value = f"{self.current_page + 1}/{total_pages} | {total}"
        self.prev_page_button.disabled = self.current_page <= 0
        self.next_page_button.disabled = self.current_page >= (total_pages - 1)

    def _session_card_palette(self, session: SessionRecord) -> tuple[str, str]:
        selected = session.id in self.selected_ids
        archived = session.is_archived
        bg = "#EAF6F1" if selected else "#FFF8EE" if archived else "#FFFFFFF8"
        border_color = "#9FCFB9" if selected else "#E7D1A8" if archived else "#D8E2EB"
        return bg, border_color

    def _refresh_visible_session_card(self, session_id: str) -> None:
        session = self.session_lookup.get(session_id)
        card = self.visible_session_cards.get(session_id)
        if session is None or card is None:
            return

        bg, border_color = self._session_card_palette(session)
        card.bgcolor = bg
        card.border = ft.border.all(1, border_color)

        checkbox = self.visible_session_checkboxes.get(session_id)
        if checkbox is not None:
            checkbox.value = session_id in self.selected_ids

    def _refresh_visible_selection_state(self) -> None:
        for session_id in list(self.visible_session_cards):
            self._refresh_visible_session_card(session_id)

    def _build_session_card(self, session: SessionRecord) -> ft.Control:
        archived = session.is_archived
        selected = session.id in self.selected_ids
        bg, border_color = self._session_card_palette(session)

        chip_bg, chip_fg = _PROVIDER_ACCENT[session.provider]
        summary = self._session_list_summary(session)

        title = ft.Text(
            shorten_middle(session.title, 68),
            size=14,
            weight=ft.FontWeight.W_600,
            color="#132238",
            font_family="Segoe UI",
            selectable=True,
        )

        summary_text = ft.Text(
            self._short(summary, 120),
            size=11,
            color="#496079",
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
            selectable=True,
        )

        path_text = ft.Text(
            shorten_middle(str(session.path), 88),
            size=11,
            color="#5A7088",
            selectable=True,
        )

        right_column = ft.Column(
            [
                ft.Text(human_size(session.size_bytes), size=12, weight=ft.FontWeight.W_600, color="#24415E", selectable=True),
                ft.Text(format_datetime(session.modified_at), size=11, color="#5A7088", selectable=True),
                ft.Text(session.id[:12], size=10, color="#6E8198", selectable=True),
            ],
            spacing=2,
            horizontal_alignment=ft.CrossAxisAlignment.END,
        )

        checkbox = ft.Checkbox(
            value=selected,
            active_color="#1B7A4E",
            on_change=lambda e, sid=session.id: self._on_toggle_selected(sid, bool(e.control.value)),
        )

        badges: list[ft.Control] = [
            ft.Container(
                padding=ft.padding.symmetric(horizontal=10, vertical=5),
                border_radius=999,
                bgcolor=chip_bg,
                content=ft.Text(_provider_label(session.provider), size=10, color=chip_fg, weight=ft.FontWeight.W_600),
            )
        ]
        if archived:
            badges.append(
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=5),
                    border_radius=999,
                    bgcolor="#FFF0D8",
                    content=ft.Text("archived", size=10, color="#8A5A14", weight=ft.FontWeight.W_600),
                )
            )

        detail_trigger = ft.Container(
            expand=True,
            padding=ft.padding.symmetric(horizontal=2, vertical=2),
            border_radius=10,
            content=ft.Column([title, summary_text, path_text], spacing=4, expand=True),
            on_click=lambda e, s=session: self._set_detail(s),
        )

        card = ft.Container(
            padding=10,
            border_radius=14,
            border=ft.border.all(1, border_color),
            bgcolor=bg,
            shadow=ft.BoxShadow(
                spread_radius=0,
                blur_radius=14,
                color="#12273A0E",
                offset=ft.Offset(0, 4),
            ),
            animate=ft.Animation(180, ft.AnimationCurve.EASE_OUT),
            content=ft.Row(
                [
                    checkbox,
                    ft.Row(badges, spacing=6, tight=True),
                    detail_trigger,
                    right_column,
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        self.visible_session_cards[session.id] = card
        self.visible_session_checkboxes[session.id] = checkbox
        return card

    def _preview_role_style(self, role: str) -> tuple[str, str, str]:
        normalized = (role or "").strip().lower()
        if normalized == "user":
            return "USER", self.preview_user_color, self.preview_user_bg
        if normalized == "assistant":
            return "ASSISTANT", self.preview_assistant_color, self.preview_assistant_bg
        return "ENTRY", self.preview_entry_color, self.preview_entry_bg

    def _parse_preview_lines(self, preview: str) -> list[tuple[str, str]]:
        parsed: list[tuple[str, str]] = []
        for raw_line in (preview or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            matched = re.match(r"^(user|assistant|entry)\s*:\s*(.+)$", line, flags=re.IGNORECASE)
            if matched:
                role = matched.group(1).strip().lower()
                message = matched.group(2).strip()
            else:
                role = "entry"
                message = line
            if message:
                parsed.append((role, message))
        return parsed

    def _set_detail_preview(self, preview: str) -> None:
        controls: list[ft.Control] = []
        for role, message in self._parse_preview_lines(preview):
            role_label, role_color, bg_color = self._preview_role_style(role)
            controls.append(
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=8),
                    border_radius=10,
                    bgcolor=bg_color,
                    border=ft.border.all(1, "#D7E2EC"),
                    content=ft.Column(
                        [
                            ft.Text(
                                role_label,
                                size=10,
                                weight=ft.FontWeight.W_700,
                                color=role_color,
                                selectable=True,
                            ),
                            ft.Text(message, size=12, color="#223A52", selectable=True),
                        ],
                        spacing=2,
                        tight=True,
                    ),
                )
            )
        self.detail_preview_list.controls = controls

    def _set_detail(self, session: SessionRecord) -> None:
        summary, preview, stats = self._get_session_context(session)
        self.current_detail_session_id = session.id
        self.detail_title.value = session.title
        self.detail_meta.value = (
            f"{_provider_label(session.provider)} | {'archived' if session.is_archived else 'active'} | "
            f"{human_size(session.size_bytes)} | {format_datetime(session.modified_at)}"
        )
        self.detail_stats.value = self._format_stats_line(stats)
        self.detail_summary.value = summary
        self.detail_summary.read_only = False
        self.detail_original_summary = summary
        self._set_detail_preview(preview)
        self.detail_path.value = str(session.path)
        self.detail_root.value = str(session.root)
        self.detail_id.value = session.id
        self._refresh_save_description_button()
        self.open_session_file_button.disabled = False
        self.page.update()

    def _clear_detail(self) -> None:
        self.current_detail_session_id = None
        self.detail_title.value = "No session selected"
        self.detail_meta.value = ""
        self.detail_stats.value = ""
        self.detail_summary.value = ""
        self.detail_summary.read_only = True
        self.detail_original_summary = ""
        self._set_detail_preview("")
        self.detail_path.value = ""
        self.detail_root.value = ""
        self.detail_id.value = ""
        self._refresh_save_description_button()
        self.open_session_file_button.disabled = True

    def _detail_summary_changed(self) -> bool:
        if not self.current_detail_session_id:
            return False
        if self.detail_summary.read_only:
            return False
        return (self.detail_summary.value or "") != self.detail_original_summary

    def _refresh_save_description_button(self) -> None:
        self.save_description_button.disabled = not self._detail_summary_changed()

    def _on_detail_summary_change(self, e: ft.ControlEvent) -> None:
        self._refresh_save_description_button()
        self.page.update()

    def _open_file_path(self, path: Path) -> None:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _on_open_session_file(self, e: ft.ControlEvent) -> None:
        session_id = self.current_detail_session_id
        if not session_id:
            self._show_snack("Select a session first.", error=True)
            return

        session = self.session_lookup.get(session_id)
        if session is None:
            self._show_snack("Session not found. Please scan again.", error=True)
            return

        if not session.path.exists():
            self._show_snack("Session file not found on disk.", error=True)
            return

        try:
            self._open_file_path(session.path)
            self._show_snack("Opened session file.")
        except Exception as exc:  # noqa: BLE001
            _runtime_log(f"open_session_file:error {exc}")
            self._show_snack(f"Open failed: {exc}", error=True)

    def _on_save_description(self, e: ft.ControlEvent) -> None:
        session_id = self.current_detail_session_id
        if not session_id:
            self._show_snack("Select a session first.", error=True)
            return

        session = self.session_lookup.get(session_id)
        if session is None:
            self._show_snack("Session not found. Please scan again.", error=True)
            return

        raw = (self.detail_summary.value or "").strip()
        if raw:
            persisted, reason = self._persist_description_to_session_file(session, raw)
            if persisted:
                self.custom_descriptions.pop(session_id, None)
                saved_summary, saved_preview, saved_stats = self._build_session_context(session)
                self.session_summaries[session_id] = saved_summary
                self.session_previews[session_id] = saved_preview
                self.session_stats[session_id] = saved_stats
                self.detail_summary.value = saved_summary
                self.detail_original_summary = saved_summary
                self._set_detail_preview(saved_preview)
                self.detail_stats.value = self._format_stats_line(saved_stats)
                _runtime_log(f"description_sync:ok session={session_id} reason={reason}")
                if reason == "saved+title+index+history":
                    message = "Description synced to session file, Claude custom-title, index, and history."
                elif reason == "saved+title+index":
                    message = "Description synced to session file, Claude custom-title, and index."
                elif reason == "saved+title+history":
                    message = "Description synced to session file, Claude custom-title, and history."
                elif reason == "saved+index+history":
                    message = "Description synced to session file, Claude index, and history."
                elif reason == "saved+index":
                    message = "Description synced to session file and Claude index."
                elif reason == "saved+history":
                    message = "Description synced to session file and Claude history."
                elif reason == "saved":
                    message = "Description synced to session file."
                else:
                    message = f"Description synced to session file ({reason})."
            else:
                self.custom_descriptions[session_id] = raw
                self.session_summaries[session_id] = raw
                self.detail_summary.value = raw
                self.detail_original_summary = raw
                _runtime_log(f"description_sync:fallback session={session_id} reason={reason}")
                message = f"Saved locally only: {reason}"
        else:
            self.custom_descriptions.pop(session_id, None)
            default_summary, default_preview, default_stats = self._build_session_context(session)
            self.session_summaries[session_id] = default_summary
            self.session_previews[session_id] = default_preview
            self.session_stats[session_id] = default_stats
            self.detail_summary.value = default_summary
            self.detail_original_summary = default_summary
            self._set_detail_preview(default_preview)
            self.detail_stats.value = self._format_stats_line(default_stats)
            message = "Description reset to auto summary."

        try:
            self._save_custom_descriptions()
        except Exception as exc:  # noqa: BLE001
            self._show_snack(f"Save failed: {exc}", error=True)
            return

        self._render_sessions()
        self._refresh_save_description_button()
        self.page.update()
        self._show_snack(message)

    def _on_apply(self, e: ft.ControlEvent) -> None:
        self._apply_filters()

    def _on_limit_change(self, e: ft.ControlEvent) -> None:
        value = (self.limit_input.value or "").strip()
        if not value or value.isdigit():
            self._apply_filters()

    def _on_reset(self, e: ft.ControlEvent) -> None:
        self.keyword_input.value = ""
        self.sort_select.value = "time_desc"
        self.before_input.value = ""
        self.after_input.value = ""
        self.before_date_picker.value = None
        self.after_date_picker.value = None
        self.limit_input.value = str(_PAGE_SIZE_DEFAULT)
        self.provider_select.value = _PROVIDER_ORDER[0].value
        self.archive_scope = ArchiveScope.ACTIVE
        self._refresh_archive_scope_controls()
        self.current_page = 0
        self._apply_filters()

    def _on_toggle_metrics(self, e: ft.ControlEvent) -> None:
        self.metrics_container.visible = not self.metrics_container.visible
        if self.metrics_toggle_button is not None:
            self.metrics_toggle_button.text = "Hide" if self.metrics_container.visible else "Expand"
        self.page.update()

    def _on_toggle_selected(self, session_id: str, checked: bool) -> None:
        if checked:
            self.selected_ids.add(session_id)
        else:
            self.selected_ids.discard(session_id)
        self._refresh_visible_session_card(session_id)
        self._update_metrics()
        self.page.update()

    def _on_select_all(self, e: ft.ControlEvent) -> None:
        for session in self.all_sessions:
            self.selected_ids.add(session.id)
        self._refresh_visible_selection_state()
        self._update_metrics()
        self.page.update()

    def _on_select_all_filtered(self, e: ft.ControlEvent) -> None:
        for session in self.filtered_sessions:
            self.selected_ids.add(session.id)
        self._refresh_visible_selection_state()
        self._update_metrics()
        self.page.update()

    def _on_exclude_archived_selection(self, e: ft.ControlEvent) -> None:
        before_count = len(self.selected_ids)
        self.selected_ids = {
            sid for sid in self.selected_ids if sid in self.session_lookup and not self.session_lookup[sid].is_archived
        }
        removed_count = before_count - len(self.selected_ids)
        self._refresh_visible_selection_state()
        self._update_metrics()
        self.page.update()
        if removed_count:
            self._show_snack(f"Excluded {removed_count} archived sessions from selection.")
        else:
            self._show_snack("No archived sessions were selected.")

    def _on_clear_selection(self, e: ft.ControlEvent) -> None:
        self.selected_ids.clear()
        self._refresh_visible_selection_state()
        self._update_metrics()
        self.page.update()

    def _on_prev_page(self, e: ft.ControlEvent) -> None:
        self.current_page -= 1
        self._render_sessions()
        self.page.update()

    def _on_next_page(self, e: ft.ControlEvent) -> None:
        self.current_page += 1
        self._render_sessions()
        self.page.update()

    def _on_rescan(self, e: ft.ControlEvent) -> None:
        if self.scan_in_progress:
            self._show_snack("Scan already running.")
            return

        self._toggle_loading(True, "Scanning...")
        self.page.run_task(self._scan_on_demand)

    def _selected_sessions(self) -> list[SessionRecord]:
        return [self.session_lookup[sid] for sid in self.selected_ids if sid in self.session_lookup]

    def _remove_deleted_sessions_from_state(self, deleted_sessions: list[SessionRecord]) -> bool:
        deleted_ids = {session.id for session in deleted_sessions}
        if not deleted_ids:
            return False

        removed_custom = False
        for session_id in deleted_ids:
            if self.custom_descriptions.pop(session_id, None) is not None:
                removed_custom = True
            self.session_summaries.pop(session_id, None)
            self.session_previews.pop(session_id, None)
            self.session_stats.pop(session_id, None)

        self.all_sessions = [session for session in self.all_sessions if session.id not in deleted_ids]
        self.session_lookup = {item.id: item for item in self.all_sessions}
        self.selected_ids = {sid for sid in self.selected_ids if sid in self.session_lookup}

        if self.current_detail_session_id in deleted_ids:
            self._clear_detail()

        self._apply_filters(update_page=False)
        return removed_custom

    def _on_delete_request(self, e: ft.ControlEvent) -> None:
        selected_count = self._selected_session_count()
        if selected_count == 0:
            self._show_snack("Select sessions first.", error=True)
            return
        archived_count = self._selected_archived_count()
        _runtime_log(
            f"delete:request selected={selected_count} dry_run={bool(self.dry_run_switch.value)} purge={bool(self.purge_switch.value)}"
        )

        mode_text = "permanently delete" if self.purge_switch.value else "move to recycle bin"
        if self.dry_run_switch.value:
            confirm_text = (
                f"Preview delete for {selected_count} selected sessions. "
                "Dry-run is ON, so no files will be deleted."
            )
        else:
            confirm_text = f"Delete {selected_count} selected sessions and {mode_text}?"
        if archived_count:
            confirm_text = (
                f"{confirm_text} This batch still includes {archived_count} archived session(s). "
                "Use 'Exclude Archived' if you want to keep them out of deletion."
            )
        self.pending_delete_ids = tuple(sid for sid in self.selected_ids if sid in self.session_lookup)
        self.delete_confirm_text.value = confirm_text

        try:
            self.page.show_dialog(self.delete_confirm_dialog)
        except Exception as exc:  # noqa: BLE001
            _runtime_log(f"delete_dialog:show_error {exc}")
            self._show_snack(f"Open confirm dialog failed: {exc}", error=True)
            return

    def _on_delete_dialog_cancel(self, e: ft.ControlEvent) -> None:
        self.pending_delete_ids = ()
        self._close_dialog(self.delete_confirm_dialog)

    def _on_delete_dialog_confirm(self, e: ft.ControlEvent) -> None:
        targets = [self.session_lookup[sid] for sid in self.pending_delete_ids if sid in self.session_lookup]
        self.pending_delete_ids = ()
        if not targets:
            self._close_dialog(self.delete_confirm_dialog)
            self._show_snack("Selected sessions are no longer available. Please scan again.", error=True)
            return
        self._confirm_delete(self.delete_confirm_dialog, targets)

    def _close_dialog(self, dialog: ft.AlertDialog) -> None:
        try:
            self.page.pop_dialog()
        except Exception:
            dialog.open = False
            self.page.update()

    def _confirm_delete(self, dialog: ft.AlertDialog, targets: list[SessionRecord]) -> None:
        self._close_dialog(dialog)
        purge = bool(self.purge_switch.value)
        dry_run = bool(self.dry_run_switch.value)
        _runtime_log(
            f"delete:confirm selected={len(targets)} dry_run={dry_run} purge={purge}"
        )
        self._toggle_loading(True, "Deleting sessions...")

        self.page.run_task(self._delete_selected_async, list(targets), purge, dry_run)

    async def _delete_selected_async(self, targets: list[SessionRecord], purge: bool, dry_run: bool) -> None:
        snack_message: str | None = None
        snack_error = False

        try:
            outcome = await asyncio.to_thread(
                delete_sessions,
                targets,
                purge=purge,
                dry_run=dry_run,
            )
            await asyncio.to_thread(
                append_delete_log,
                log_path(self.config),
                targets,
                outcome,
                purge=purge,
                dry_run=dry_run,
            )

            deleted_count = len(outcome.deleted)
            failed_count = len(outcome.failed)

            if dry_run:
                snack_message = f"Dry-run completed: matched {deleted_count} sessions. No files were deleted."
                self.status_text.value = f"Dry-run checked {deleted_count} sessions"
                self._update_metrics()
            else:
                removed_custom = self._remove_deleted_sessions_from_state(outcome.deleted)
                if removed_custom:
                    try:
                        await asyncio.to_thread(self._save_custom_descriptions)
                    except Exception as exc:  # noqa: BLE001
                        self._show_snack(f"Description save failed: {exc}", error=True)

                now_label = datetime.now().strftime("%Y-%m-%d %H:%M")
                if failed_count == 0:
                    snack_message = f"Delete successful: deleted {deleted_count} sessions."
                    self.status_text.value = f"Deleted at {now_label} | removed {deleted_count}"
                else:
                    snack_message = f"Delete completed: deleted {deleted_count}, failed {failed_count}."
                    snack_error = True
                    self.status_text.value = f"Deleted at {now_label} | removed {deleted_count} failed {failed_count}"
        except Exception as exc:  # noqa: BLE001
            _runtime_log(f"delete:error {exc}")
            snack_message = f"Delete failed: {exc}"
            snack_error = True
        finally:
            self._toggle_loading(False)

        if snack_message:
            self._show_snack(snack_message, error=snack_error)



def _resolve_window_icon() -> str | None:
    candidates: list[Path] = []

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "clijanitor.ico",
            exe_dir / "assets" / "clijanitor.ico",
        ])

    project_root = Path(__file__).resolve().parents[2]
    candidates.append(project_root / "assets" / "clijanitor.ico")

    for candidate in candidates:
        if candidate.exists():
            return str(candidate)

    return None


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CliJanitor.Desktop")
    except Exception:
        return

def _launch(page: ft.Page) -> None:
    JanitorDesktop(page).build()


def _ensure_flet_desktop_available() -> None:
    try:
        import flet.version as flet_version
        import flet_desktop.version as desktop_version
    except Exception as exc:
        raise RuntimeError(
            "Missing desktop runtime 'flet-desktop'. Install with: pip install flet-desktop==0.80.5"
        ) from exc

    if desktop_version.version != flet_version.flet_version:
        raise RuntimeError(
            f"flet ({flet_version.flet_version}) and flet-desktop ({desktop_version.version}) version mismatch."
        )


def run() -> None:
    _runtime_log("run:begin")
    _set_windows_app_id()
    _ensure_flet_desktop_available()
    _runtime_log("run:flet_app_start")
    ft.run(_launch, view=ft.AppView.FLET_APP_HIDDEN)


if __name__ == "__main__":
    run()










