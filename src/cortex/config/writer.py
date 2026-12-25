"""Allowlisted, validated, atomic configuration writer (#247).

Only keys in :data:`cortex.config.readout.EDITABLE_KEYS` whose effective source
is not the environment may be changed. The candidate is built by editing only
the targeted YAML lines (comments and unrelated lines survive), validated via
:func:`cortex.config.loader.load_settings` on a temporary file, backed up under
``<safety store>/config-backups/`` and replaced atomically. Any rejection or
failure leaves the original file byte-identical.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from cortex.config.loader import load_settings
from cortex.config.models import Settings
from cortex.config.readout import (
    _SECTIONS,
    EDITABLE_KEYS,
    _field_name,
    _is_secret,
    _slice_class,
    _source_for_key,
    _value_from_settings,
)

#: The meta-tool names the composition root can register (#134). Kept here as a
#: literal because ``config`` must not import ``cortex.tools``; drift is caught
#: by a test that compares this frozenset with ``get_meta_tools()``.
KNOWN_META_TOOLS: frozenset[str] = frozenset(
    {"file_read", "file_write", "grep", "shell", "ask_user"}
)


class ConfigRejected(Exception):  # noqa: N818 - contract name from the design
    """A configuration edit rejected before any file or backup is touched."""

    def __init__(self, status_code: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail


class ConfigWriteFailed(Exception):  # noqa: N818 - contract name from the design
    """Backup or atomic write failed; the original file was left untouched."""


def _reject(status_code: int, code: str, detail: str) -> ConfigRejected:
    return ConfigRejected(status_code, code, detail)


def _parse_key(raw_key: Any) -> tuple[str, str]:
    if not isinstance(raw_key, str):
        raise _reject(400, "invalid_request", "configuration keys must be strings")
    parts = raw_key.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise _reject(
            400,
            "invalid_request",
            f"invalid configuration key {raw_key!r}: expected <section>.<key>",
        )
    return parts[0], parts[1]


def _validate_key(section: str, key: str) -> None:
    if section not in _SECTIONS:
        raise _reject(
            400, "invalid_request", f"unknown configuration section: {section!r}"
        )
    slice_cls = _slice_class(section)
    field_name_in_model = _field_name(section, key)
    field = slice_cls.model_fields.get(field_name_in_model)
    if field is None:
        raise _reject(400, "invalid_request", f"unknown configuration key: {section}.{key}")
    if _is_secret(section, key, field) or key not in EDITABLE_KEYS.get(section, frozenset()):
        raise _reject(
            400,
            "invalid_request",
            f"configuration key is not editable: {section}.{key}",
        )


def _validate_tools_allow(section: str, key: str, value: Any) -> None:
    if (section, key) != ("tools", "allow"):
        return
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise _reject(
            422,
            "validation_error",
            "tools.allow must be a list of meta-tool names",
        )
    unknown = sorted(set(value) - KNOWN_META_TOOLS)
    if unknown:
        known = ", ".join(sorted(KNOWN_META_TOOLS))
        raise _reject(
            422,
            "validation_error",
            f"unknown meta tool(s): {', '.join(unknown)}; known: {known}",
        )


def _validate_changes(
    changes: Any, config_path: Path
) -> list[tuple[str, str, str, Any]]:
    if not isinstance(changes, dict) or not changes:
        raise _reject(
            400,
            "invalid_request",
            "changes must be a non-empty mapping of <section>.<key> to value",
        )
    validated: list[tuple[str, str, str, Any]] = []
    for raw_key, value in changes.items():
        section, key = _parse_key(raw_key)
        _validate_key(section, key)
        if _source_for_key(config_path, section, key) == "env":
            raise _reject(
                409,
                "env_locked",
                f"{section}.{key} is locked by the environment (source: env)",
            )
        _validate_tools_allow(section, key, value)
        validated.append((raw_key, section, key, value))
    return validated


def _serialize_yaml_value(value: Any) -> str:
    """Single-line YAML/JSON representation safe to splice into a value slot."""
    try:
        dumped = yaml.safe_dump(
            value,
            default_flow_style=True,
            sort_keys=False,
            allow_unicode=True,
            width=10**9,
        )
    except yaml.YAMLError:
        dumped = ""
    if dumped.endswith("\n...\n"):
        dumped = dumped[:-5]
    dumped = dumped.rstrip("\n")
    if not dumped or "\n" in dumped:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return dumped


def _section_header(section: str) -> re.Pattern[str]:
    return re.compile(rf"^(?P<indent>[ ]*){re.escape(section)}[ ]*:[ ]*(?P<rest>.*)$")


def _find_section(
    lines: list[str], section: str
) -> tuple[int, int] | None:
    header = _section_header(section)
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        match = header.match(body)
        if match is None or match.group("indent"):
            continue
        rest = match.group("rest").strip()
        if rest and not rest.startswith("#"):
            continue
        end = len(lines)
        for following in range(index + 1, len(lines)):
            candidate = lines[following].rstrip("\r\n")
            if not candidate.strip():
                continue
            if candidate[0] not in (" ", "\t", "#"):
                end = following
                break
        return index, end
    return None


def _split_inline_comment(rest: str) -> tuple[str, str]:
    quote: str | None = None
    escaped = False
    for index, char in enumerate(rest):
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\" and quote == '"':
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "#" and (index == 0 or rest[index - 1].isspace()):
            start = index
            while start > 0 and rest[start - 1] in (" ", "\t"):
                start -= 1
            return rest[:start], rest[start:]
    return rest, ""


def _child_indent(lines: list[str], start: int, end: int) -> str:
    for line in lines[start + 1 : end]:
        body = line.rstrip("\r\n")
        stripped = body.lstrip(" \t")
        if stripped and not stripped.startswith("#"):
            return body[: len(body) - len(stripped)]
    return "  "


def _apply_edit(lines: list[str], section: str, key: str, serialized: str) -> None:
    found = _find_section(lines, section)
    if found is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        if "".join(lines).strip() and not "".join(lines).endswith("\n\n"):
            lines.append("\n")
        lines.append(f"{section}:\n")
        lines.append(f"  {key}: {serialized}\n")
        return

    start, end = found
    key_pattern = re.compile(
        rf"^(?P<indent>[ \t]+)(?P<key>{re.escape(key)})[ \t]*:(?P<rest>.*)$"
    )
    for index in range(start + 1, end):
        line = lines[index]
        body = line.rstrip("\r\n")
        ending = line[len(body) :]
        match = key_pattern.match(body)
        if match is None:
            continue
        _, comment = _split_inline_comment(match.group("rest"))
        lines[index] = (
            f"{match.group('indent')}{key}: {serialized}{comment}{ending}"
        )
        return

    indent = _child_indent(lines, start, end)
    insert_at = start + 1
    for index in range(start + 1, end):
        body = lines[index].rstrip("\r\n")
        if body.strip() and (body.startswith(" ") or body.startswith("\t")):
            insert_at = index + 1
    if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
        lines[insert_at - 1] += "\n"
    lines.insert(insert_at, f"{indent}{key}: {serialized}\n")


def _edit_config_text(
    original: str, edits: list[tuple[str, str, str]]
) -> str:
    lines = original.splitlines(keepends=True)
    for section, key, serialized in edits:
        _apply_edit(lines, section, key, serialized)
    return "".join(lines)


def _format_validation_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts: list[str] = []
        for error in exc.errors():
            location = ".".join(str(item) for item in error.get("loc", ()))
            message = str(error.get("msg", "invalid value"))
            parts.append(f"{location}: {message}" if location else message)
        return "; ".join(parts) or str(exc)
    return f"invalid YAML: {exc}"


def _validate_candidate(candidate_text: str) -> Settings:
    try:
        parsed = yaml.safe_load(candidate_text)
    except yaml.YAMLError as exc:
        raise _reject(422, "validation_error", f"invalid YAML: {exc}") from exc
    if not isinstance(parsed, dict):
        raise _reject(
            422, "validation_error", "configuration must be a YAML mapping"
        )

    temp_path: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".cortex-config-", suffix=".yaml")
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(candidate_text)
        return load_settings(temp_path)
    except (ValidationError, yaml.YAMLError) as exc:
        raise _reject(
            422, "validation_error", _format_validation_error(exc)
        ) from exc
    except OSError as exc:
        raise ConfigWriteFailed(
            f"could not prepare candidate configuration: {exc}"
        ) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _write_backup(
    backup_dir: Path,
    basename: str,
    timestamp: str,
    previous: bytes,
) -> Path:
    try:
        backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise ConfigWriteFailed(f"could not create backup directory: {exc}") from exc

    suffix = 0
    while True:
        name = (
            f"{basename}-{timestamp}.yaml"
            if suffix == 0
            else f"{basename}-{timestamp}-{suffix}.yaml"
        )
        candidate = backup_dir / name
        try:
            handle = open(candidate, "xb")
        except FileExistsError:
            suffix += 1
            continue
        except OSError as exc:
            raise ConfigWriteFailed(f"could not write config backup: {exc}") from exc
        try:
            with handle:
                handle.write(previous)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                candidate.chmod(0o600)
            except OSError:
                pass
        except OSError as exc:
            candidate.unlink(missing_ok=True)
            raise ConfigWriteFailed(f"could not write config backup: {exc}") from exc
        return candidate


def _atomic_write(config_path: Path, text: str, mode: int | None) -> None:
    parent = config_path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigWriteFailed(f"could not prepare config directory: {exc}") from exc

    temp_path: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{config_path.name}.", suffix=".tmp", dir=parent
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, mode if mode is not None else 0o644)
        os.replace(temp_path, config_path)
        temp_path = None
    except OSError as exc:
        raise ConfigWriteFailed(f"could not write config file: {exc}") from exc
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def apply_config_changes(
    changes: dict[str, Any],
    *,
    config_path: Path,
    safety_store_dir: Path,
) -> dict[str, Any]:
    """Validate, back up and atomically persist the allowlisted changes."""
    config_path = Path(config_path).expanduser()
    validated = _validate_changes(changes, config_path)

    previous: bytes | None = None
    existing_text = ""
    mode: int | None = None
    if config_path.exists():
        try:
            previous = config_path.read_bytes()
            existing_text = previous.decode("utf-8")
            mode = config_path.stat().st_mode & 0o777
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigWriteFailed(f"could not read config file: {exc}") from exc

    edits = [
        (section, key, _serialize_yaml_value(value))
        for _, section, key, value in validated
    ]
    candidate_text = _edit_config_text(existing_text, edits)
    candidate_settings = _validate_candidate(candidate_text)

    backup_path: Path | None = None
    if previous is not None:
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup_path = _write_backup(
            Path(safety_store_dir) / "config-backups",
            config_path.name,
            timestamp,
            previous,
        )

    _atomic_write(config_path, candidate_text, mode)

    values = {
        raw_key: _value_from_settings(candidate_settings, section, key)
        for raw_key, section, key, _ in validated
    }
    return {
        "changed": [raw_key for raw_key, _, _, _ in validated],
        "backup": str(backup_path) if backup_path is not None else None,
        "restart_required": True,
        "values": values,
    }
