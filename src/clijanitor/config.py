from __future__ import annotations

from pathlib import Path
import tomllib

import tomli_w
from pydantic import BaseModel, Field

from .models import ProviderName
from .providers import claude_code, codex, gemini
from .providers.base import ProviderDefaults

CONFIG_DIR_NAME = ".clijanitor"
CONFIG_FILE_NAME = "config.toml"
LOG_FILE_NAME = "actions.log"


class ProviderConfig(BaseModel):
    enabled: bool = True
    roots: list[Path] = Field(default_factory=list)
    include_globs: list[str] = Field(default_factory=list)
    exclude_globs: list[str] = Field(default_factory=lambda: ["**/.git/**", "**/node_modules/**"])
    max_files: int = 5000


class AppConfig(BaseModel):
    config_path: Path
    app_home: Path
    logs_dir: Path
    providers: dict[ProviderName, ProviderConfig]


def default_app_home() -> Path:
    return Path.home() / CONFIG_DIR_NAME


def default_config_path() -> Path:
    return default_app_home() / CONFIG_FILE_NAME


def log_path(config: AppConfig) -> Path:
    return config.logs_dir / LOG_FILE_NAME


def _provider_defaults() -> dict[ProviderName, ProviderDefaults]:
    return {
        ProviderName.CLAUDE_CODE: claude_code.defaults(),
        ProviderName.CODEX: codex.defaults(),
        ProviderName.GEMINI: gemini.defaults(),
    }


def build_default_config(config_path: Path | None = None) -> AppConfig:
    path = (config_path or default_config_path()).expanduser()
    app_home = path.parent
    logs_dir = app_home / "logs"

    providers: dict[ProviderName, ProviderConfig] = {}
    for provider, defaults in _provider_defaults().items():
        providers[provider] = ProviderConfig(
            enabled=True,
            roots=[p.expanduser() for p in defaults.roots],
            include_globs=list(defaults.include_globs),
            exclude_globs=list(defaults.exclude_globs),
            max_files=defaults.max_files,
        )

    return AppConfig(
        config_path=path,
        app_home=app_home,
        logs_dir=logs_dir,
        providers=providers,
    )


def _from_raw(raw: dict, config_path: Path) -> AppConfig:
    defaults_map = _provider_defaults()

    app_raw = raw.get("app", {})
    app_home = Path(app_raw.get("app_home", str(config_path.parent))).expanduser()
    logs_dir = Path(app_raw.get("logs_dir", str(app_home / "logs"))).expanduser()

    providers_raw: dict = raw.get("providers", {})
    providers: dict[ProviderName, ProviderConfig] = {}

    for provider_name, defaults in defaults_map.items():
        section = providers_raw.get(provider_name.value, {})
        roots_raw = section.get("roots", [str(r) for r in defaults.roots])
        roots = [Path(item).expanduser() for item in roots_raw]

        # Keep backward compatibility when provider defaults gain new roots.
        if provider_name in {ProviderName.GEMINI, ProviderName.CODEX}:
            existing = {root.as_posix().casefold() for root in roots}
            for default_root in defaults.roots:
                expanded = default_root.expanduser()
                key = expanded.as_posix().casefold()
                if key not in existing:
                    roots.append(expanded)
                    existing.add(key)

        max_files = int(section.get("max_files", defaults.max_files))
        if max_files < 1:
            max_files = defaults.max_files

        providers[provider_name] = ProviderConfig(
            enabled=bool(section.get("enabled", True)),
            roots=roots,
            include_globs=list(section.get("include_globs", defaults.include_globs)),
            exclude_globs=list(section.get("exclude_globs", defaults.exclude_globs)),
            max_files=max_files,
        )

    return AppConfig(
        config_path=config_path,
        app_home=app_home,
        logs_dir=logs_dir,
        providers=providers,
    )


def load_config(config_path: Path | None = None) -> AppConfig:
    path = (config_path or default_config_path()).expanduser()
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    return _from_raw(raw, path)


def write_config(config: AppConfig) -> Path:
    config.app_home.mkdir(parents=True, exist_ok=True)
    config.logs_dir.mkdir(parents=True, exist_ok=True)

    payload: dict[str, dict] = {
        "app": {
            "app_home": str(config.app_home),
            "logs_dir": str(config.logs_dir),
        },
        "providers": {},
    }

    providers_raw: dict[str, dict] = {}
    for provider_name, provider in config.providers.items():
        providers_raw[provider_name.value] = {
            "enabled": provider.enabled,
            "roots": [str(p) for p in provider.roots],
            "include_globs": provider.include_globs,
            "exclude_globs": provider.exclude_globs,
            "max_files": provider.max_files,
        }

    payload["providers"] = providers_raw

    config.config_path.parent.mkdir(parents=True, exist_ok=True)
    config.config_path.write_text(tomli_w.dumps(payload), encoding="utf-8")
    return config.config_path


def load_or_init_config(config_path: Path | None = None) -> tuple[AppConfig, bool]:
    path = (config_path or default_config_path()).expanduser()
    if not path.exists():
        config = build_default_config(path)
        write_config(config)
        return config, True

    config = load_config(path)
    config.app_home.mkdir(parents=True, exist_ok=True)
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    return config, False
