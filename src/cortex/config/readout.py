"""Effective configuration readout with per-key source and secret masking (#247).

Every value is reported with the source that actually won the ADR-0019
precedence (``env`` > ``file`` > ``dotenv`` > ``default``), the effective
validated value, whether the key may be edited from the admin panel and whether
it is a secret. Secret values (``SecretStr`` fields and the database URL) are
never returned: their value is always ``None``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, cast, get_args

import yaml
from dotenv import dotenv_values
from pydantic import AliasChoices, BaseModel, SecretStr
from pydantic.fields import FieldInfo

from cortex.config.loader import (
    _YAML_KEY_TO_FIELD,
    _resolve_env_refs,
    load_settings,
    resolve_config_file,
)
from cortex.config.models import Settings

_PROCESS_STARTED_AT = time.time()

#: The spec's editable allowlist, keyed by YAML section and YAML key name.
EDITABLE_KEYS: dict[str, frozenset[str]] = {
    "llm": frozenset(
        {
            "model",
            "judge_model",
            "base_url",
            "timeout",
            "embedding_model",
            "embedding_dimensions",
            "circuit_breaker_threshold",
            "circuit_breaker_timeout",
            "circuit_breaker_half_open_successes",
        }
    ),
    "trace": frozenset({"sidecar_url", "sidecar_timeout_s", "retention_days"}),
    "mqtt": frozenset({"client_id_prefix", "keepalive", "reconnect_interval"}),
    "logging": frozenset({"level", "format", "include_trace_id"}),
    "learning": frozenset(
        {"reservoir_size", "spectral_radius", "input_scale", "leak_rate", "ridge_lambda"}
    ),
    "tools": frozenset({"allow"}),
    "safety": frozenset(
        {
            "backup_retention",
            "backup_on_migration",
            "require_backup_before_migration",
            "snapshot_enabled",
            "shell_guard",
        }
    ),
    "access": frozenset({"base_url", "timeout_seconds", "consent_ttl_seconds"}),
    "observability": frozenset(
        {"hidden_transcript_retention_days", "debug_event_retention_days"}
    ),
}

#: Non-``SecretStr`` values that carry credentials and must be masked too.
_EXTRA_SECRET_KEYS: frozenset[tuple[str, str]] = frozenset({("database", "url")})

#: Section display order (the task list order, not ``Settings`` field order).
_SECTIONS = (
    "database",
    "llm",
    "trace",
    "mqtt",
    "app",
    "logging",
    "learning",
    "tools",
    "safety",
    "access",
    "observability",
)

_DEFAULT_CONFIG_PATH = (".config", "cortex", "config", "config.yaml")


def default_config_path() -> Path:
    """Conventional host config target when no config file can be resolved."""
    return Path.home().joinpath(*_DEFAULT_CONFIG_PATH)


def _slice_class(section: str) -> type[BaseModel]:
    annotation = Settings.model_fields[section].annotation
    return cast("type[BaseModel]", annotation)


def _field_name(section: str, yaml_key: str) -> str:
    return _YAML_KEY_TO_FIELD.get(section, {}).get(yaml_key, yaml_key)


def _yaml_key(section: str, field_name: str) -> str:
    for yaml_name, mapped in _YAML_KEY_TO_FIELD.get(section, {}).items():
        if mapped == field_name:
            return yaml_name
    return field_name


def _env_names(slice_cls: type[BaseModel], field_name: str, field: FieldInfo) -> tuple[str, ...]:
    """Every environment variable name pydantic-settings accepts for a field."""
    prefix = str(slice_cls.model_config.get("env_prefix", ""))
    names: list[str] = []
    validation_alias = field.validation_alias
    if isinstance(validation_alias, AliasChoices):
        for choice in validation_alias.choices:
            if isinstance(choice, str):
                names.append(choice.upper())
    elif isinstance(validation_alias, str):
        names.append(validation_alias.upper())
    names.append(f"{prefix}{field_name}".upper())
    seen: list[str] = []
    for name in names:
        if name and name not in seen:
            seen.append(name)
    return tuple(seen)


def _type_is_secret(annotation: Any) -> bool:
    if annotation is SecretStr:
        return True
    if isinstance(annotation, type) and issubclass(annotation, SecretStr):
        return True
    return any(_type_is_secret(arg) for arg in get_args(annotation))


def _is_secret(section: str, yaml_key: str, field: FieldInfo) -> bool:
    return (section, yaml_key) in _EXTRA_SECRET_KEYS or _type_is_secret(field.annotation)


def _json_safe(value: Any) -> Any:
    if isinstance(value, SecretStr):
        return None
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _option_sets() -> tuple[dict[str, str], dict[str, str]]:
    env_map = {key.upper(): value for key, value in os.environ.items()}
    dotenv_path = Path.cwd() / ".env"
    dotenv_map = (
        {
            key.upper(): value
            for key, value in dotenv_values(dotenv_path).items()
            if value is not None
        }
        if dotenv_path.is_file()
        else {}
    )
    return env_map, dotenv_map


def _raw_file_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        return {}
    with open(config_path, encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    return loaded if isinstance(loaded, dict) else {}


def _source_from_context(
    slice_cls: type[BaseModel],
    field_name: str,
    field: FieldInfo,
    yaml_key_name: str,
    raw_section: Any,
    env_map: dict[str, str],
    dotenv_map: dict[str, str],
) -> str:
    names = _env_names(slice_cls, field_name, field)
    if any(name in env_map for name in names):
        return "env"
    if isinstance(raw_section, dict) and yaml_key_name in raw_section:
        if _resolve_env_refs(raw_section[yaml_key_name]) is not None:
            return "file"
    if any(name in dotenv_map for name in names):
        return "dotenv"
    return "default"


def _source_for_key(config_path: Path, section: str, yaml_key_name: str) -> str:
    """Resolve only the source of one key (used by the writer's env-lock check)."""
    slice_cls = _slice_class(section)
    field_name = _field_name(section, yaml_key_name)
    field = slice_cls.model_fields[field_name]
    raw_section = _raw_file_config(config_path).get(section)
    env_map, dotenv_map = _option_sets()
    return _source_from_context(
        slice_cls,
        field_name,
        field,
        yaml_key_name,
        raw_section,
        env_map,
        dotenv_map,
    )


def _value_from_settings(settings: Settings, section: str, yaml_key_name: str) -> Any:
    field_name = _field_name(section, yaml_key_name)
    slice_obj = getattr(settings, section)
    return _json_safe(getattr(slice_obj, field_name))


def config_snapshot(
    config_path: Path | None = None,
    process_started_at: float | None = None,
) -> dict[str, Any]:
    """Return the effective configuration with per-key source and flags.

    ``sections[section][key]`` is ``{value, source, editable, secret}`` for
    every field of :class:`Settings`; secrets always answer ``value=None``.
    ``restart_required`` is true iff the config file exists and its mtime is
    newer than the process start (module import time by default).
    """
    target = (
        Path(config_path).expanduser()
        if config_path is not None
        else (resolve_config_file() or default_config_path())
    )
    started_at = _PROCESS_STARTED_AT if process_started_at is None else process_started_at

    raw_yaml = _raw_file_config(target)
    env_map, dotenv_map = _option_sets()
    settings = load_settings(target) if target.is_file() else Settings()

    sections: dict[str, dict[str, dict[str, Any]]] = {}
    for section in _SECTIONS:
        slice_cls = _slice_class(section)
        slice_obj = getattr(settings, section)
        raw_section = raw_yaml.get(section)
        entries: dict[str, dict[str, Any]] = {}
        for field_name, field in slice_cls.model_fields.items():
            yaml_key_name = _yaml_key(section, field_name)
            source = _source_from_context(
                slice_cls,
                field_name,
                field,
                yaml_key_name,
                raw_section,
                env_map,
                dotenv_map,
            )
            secret = _is_secret(section, yaml_key_name, field)
            editable = (
                not secret
                and yaml_key_name in EDITABLE_KEYS.get(section, frozenset())
                and source != "env"
            )
            value = None if secret else _json_safe(getattr(slice_obj, field_name))
            entries[yaml_key_name] = {
                "value": value,
                "source": source,
                "editable": editable,
                "secret": secret,
            }
        sections[section] = entries

    restart_required = False
    if target.is_file():
        try:
            restart_required = target.stat().st_mtime > started_at
        except OSError:
            restart_required = False

    return {
        "config_file": str(target),
        "restart_required": restart_required,
        "sections": sections,
    }
