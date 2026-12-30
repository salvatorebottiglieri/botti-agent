"""Readout and writer contracts for the admin configuration surface (#247)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from cortex.api.auth import get_api_key
from cortex.api.main import create_api_app
from cortex.api.routes import admin_panel
from cortex.config.loader import load_settings
from cortex.config.models import Settings
from cortex.config.readout import config_snapshot
from cortex.config.writer import (
    KNOWN_META_TOOLS,
    ConfigRejected,
    ConfigWriteFailed,
    apply_config_changes,
)

_ENV_VARS = (
    "CONFIG_FILE",
    "DATABASE_URL",
    "DB_POOL_MIN_SIZE",
    "DB_POOL_MAX_SIZE",
    "DB_POOL_TIMEOUT",
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_JUDGE_MODEL",
    "LLM_BASE_URL",
    "LLM_EMBEDDING_MODEL",
    "LLM_EMBEDDING_DIMENSIONS",
    "LLM_TIMEOUT",
    "LLM_EXTRA_HEADERS",
    "LLM_PRICING",
    "LLM_CIRCUIT_BREAKER_THRESHOLD",
    "LLM_CIRCUIT_BREAKER_TIMEOUT",
    "LLM_CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES",
    "CIRCUIT_BREAKER_THRESHOLD",
    "CIRCUIT_BREAKER_TIMEOUT",
    "CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES",
    "MQTT_BROKER_URL",
    "MQTT_USERNAME",
    "MQTT_PASSWORD",
    "MQTT_CLIENT_ID_PREFIX",
    "MQTT_KEEPALIVE",
    "MQTT_RECONNECT_INTERVAL",
    "TRACE_SIDECAR_URL",
    "TRACE_SIDECAR_TIMEOUT_S",
    "TRACE_RETENTION_DAYS",
    "APP_HOST",
    "APP_PORT",
    "APP_RELOAD",
    "APP_WORKERS",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LOG_INCLUDE_TRACE_ID",
    "LEARNING_RESERVOIR_SIZE",
    "LEARNING_SPECTRAL_RADIUS",
    "LEARNING_INPUT_SCALE",
    "LEARNING_LEAK_RATE",
    "LEARNING_RIDGE_LAMBDA",
    "TOOLS_ALLOW",
    "SAFETY_STORE_DIR",
    "SAFETY_BACKUP_RETENTION",
    "SAFETY_BACKUP_ON_MIGRATION",
    "SAFETY_REQUIRE_BACKUP_BEFORE_MIGRATION",
    "SAFETY_SNAPSHOT_ENABLED",
    "SAFETY_SHELL_GUARD",
    "ACCESS_ENABLED",
    "ACCESS_SOCKET",
    "ACCESS_BASE_URL",
    "ACCESS_TOKEN_FILE",
    "ACCESS_TIMEOUT_SECONDS",
    "ACCESS_CONSENT_TTL_SECONDS",
    "OBSERVABILITY_HIDDEN_TRANSCRIPT_RETENTION_DAYS",
    "OBSERVABILITY_DEBUG_EVENT_RETENTION_DAYS",
)

_ALLOWED = {
    "llm": {
        "model",
        "judge_model",
        "base_url",
        "timeout",
        "embedding_model",
        "embedding_dimensions",
        "circuit_breaker_threshold",
        "circuit_breaker_timeout",
        "circuit_breaker_half_open_successes",
    },
    "trace": {"sidecar_url", "sidecar_timeout_s", "retention_days"},
    "mqtt": {"client_id_prefix", "keepalive", "reconnect_interval"},
    "logging": {"level", "format", "include_trace_id"},
    "learning": {"reservoir_size", "spectral_radius", "input_scale", "leak_rate", "ridge_lambda"},
    "tools": {"allow"},
    "safety": {
        "backup_retention",
        "backup_on_migration",
        "require_backup_before_migration",
        "snapshot_enabled",
        "shell_guard",
    },
    "access": {"base_url", "timeout_seconds", "consent_ttl_seconds"},
    "observability": {"hidden_transcript_retention_days", "debug_event_retention_days"},
}

_SECTION_KEYS = {
    "database": {"url", "pool_min_size", "pool_max_size", "pool_timeout"},
    "llm": {
        "provider",
        "api_key",
        "model",
        "judge_model",
        "base_url",
        "embedding_model",
        "embedding_dimensions",
        "timeout",
        "extra_headers",
        "circuit_breaker_threshold",
        "circuit_breaker_timeout",
        "circuit_breaker_half_open_successes",
        "pricing",
    },
    "trace": {"sidecar_url", "sidecar_timeout_s", "retention_days"},
    "mqtt": {
        "broker_url",
        "username",
        "password",
        "client_id_prefix",
        "keepalive",
        "reconnect_interval",
    },
    "app": {"host", "port", "reload", "workers"},
    "logging": {"level", "format", "include_trace_id"},
    "learning": {
        "reservoir_size",
        "spectral_radius",
        "input_scale",
        "leak_rate",
        "ridge_lambda",
    },
    "tools": {"allow"},
    "safety": {
        "store_dir",
        "backup_retention",
        "backup_on_migration",
        "require_backup_before_migration",
        "snapshot_enabled",
        "shell_guard",
    },
    "access": {
        "enabled",
        "socket",
        "base_url",
        "token_file",
        "timeout_seconds",
        "consent_ttl_seconds",
    },
    "observability": {
        "hidden_transcript_retention_days",
        "debug_event_retention_days",
    },
}

_ROUTE_HEADERS = {"Authorization": "Bearer dummy-key"}


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No developer env or repo `.env` leaks into config assertions."""
    monkeypatch.chdir(tmp_path)
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cortex.api.dependencies._app_state", None)
    monkeypatch.setenv("LLM_API_KEY", "test-secret-key")


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        llm={"api_key": "test-secret-key"},
        safety={"store_dir": str(tmp_path / "safety")},
    )


def _write_config(tmp_path: Path, body: str) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(body, encoding="utf-8")
    return config


# ─── Readout ──────────────────────────────────────────────────────────────────


def test_known_meta_tools_matches_the_registry() -> None:
    """A tool registered later must fail this test instead of silently drifting."""
    from cortex.tools.meta import get_meta_tools

    assert KNOWN_META_TOOLS == frozenset(tool.name for tool in get_meta_tools())


def test_snapshot_covers_every_section_and_key(tmp_path: Path) -> None:
    snapshot = config_snapshot(tmp_path / "missing.yaml", process_started_at=0.0)

    sections = snapshot["sections"]
    assert set(sections) == set(_SECTION_KEYS)
    for section, keys in _SECTION_KEYS.items():
        assert set(sections[section]) == keys, section
    json.dumps(snapshot)


def test_sources_follow_env_file_dotenv_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(
        tmp_path,
        "llm:\n"
        "  model: file-model\n"
        "  timeout: 45\n"
        "trace:\n"
        "  retention_days: 40\n"
        "  sidecar_timeout_s: 12.5\n"
        "logging:\n"
        "  level: WARNING\n",
    )
    (tmp_path / ".env").write_text(
        "LLM_MODEL=dotenv-model\n"
        "LLM_JUDGE_MODEL=dotenv-judge\n"
        "MQTT_KEEPALIVE=77\n"
        "MQTT_CLIENT_ID_PREFIX=dotenv-prefix\n"
        "TRACE_SIDECAR_TIMEOUT_S=11.0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setenv("TRACE_RETENTION_DAYS", "60")
    monkeypatch.setenv("MQTT_KEEPALIVE", "88")

    sections = config_snapshot(config, process_started_at=1.0)["sections"]

    assert sections["llm"]["model"] == {
        "value": "env-model",
        "source": "env",
        "editable": False,
        "secret": False,
    }
    assert sections["trace"]["retention_days"] == {
        "value": 60,
        "source": "env",
        "editable": False,
        "secret": False,
    }
    assert sections["mqtt"]["keepalive"] == {
        "value": 88,
        "source": "env",
        "editable": False,
        "secret": False,
    }
    assert sections["trace"]["sidecar_timeout_s"]["value"] == 12.5
    assert sections["trace"]["sidecar_timeout_s"]["source"] == "file"
    assert sections["trace"]["sidecar_timeout_s"]["editable"] is True
    assert sections["llm"]["timeout"] == {
        "value": 45,
        "source": "file",
        "editable": True,
        "secret": False,
    }
    assert sections["logging"]["level"]["value"] == "WARNING"
    assert sections["logging"]["level"]["source"] == "file"
    assert sections["llm"]["judge_model"] == {
        "value": "dotenv-judge",
        "source": "dotenv",
        "editable": True,
        "secret": False,
    }
    assert sections["mqtt"]["client_id_prefix"] == {
        "value": "dotenv-prefix",
        "source": "dotenv",
        "editable": True,
        "secret": False,
    }
    assert sections["mqtt"]["reconnect_interval"] == {
        "value": 5,
        "source": "default",
        "editable": True,
        "secret": False,
    }


def test_secrets_are_masked(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path,
        "llm:\n"
        "  api_key: yaml-secret\n"
        "mqtt:\n"
        "  password: mqtt-secret\n"
        "database:\n"
        "  url: postgresql://user:pass@host/db\n",
    )

    snapshot = config_snapshot(config, process_started_at=1.0)
    sections = snapshot["sections"]

    assert sections["llm"]["api_key"] == {
        "value": None,
        "source": "env",
        "editable": False,
        "secret": True,
    }
    assert sections["mqtt"]["password"] == {
        "value": None,
        "source": "file",
        "editable": False,
        "secret": True,
    }
    assert sections["database"]["url"] == {
        "value": None,
        "source": "file",
        "editable": False,
        "secret": True,
    }
    rendered = json.dumps(snapshot)
    for forbidden in ("test-secret-key", "yaml-secret", "mqtt-secret", "user:pass"):
        assert forbidden not in rendered


def test_editable_allowlist_and_env_locked(tmp_path: Path) -> None:
    snapshot = config_snapshot(tmp_path / "missing.yaml", process_started_at=0.0)
    sections = snapshot["sections"]

    for section, entries in sections.items():
        for key, entry in entries.items():
            expected = (
                key in _ALLOWED.get(section, set())
                and not entry["secret"]
                and entry["source"] != "env"
            )
            assert entry["editable"] is expected, (section, key, entry)
    assert sections["llm"]["api_key"]["secret"] is True
    assert sections["database"]["url"]["secret"] is True
    assert sections["llm"]["extra_headers"]["editable"] is False
    assert sections["database"]["url"]["source"] == "default"


def test_env_aliases_count_as_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CIRCUIT_BREAKER_THRESHOLD", "9")
    monkeypatch.setenv("CIRCUIT_BREAKER_TIMEOUT", "12.5")
    monkeypatch.setenv("CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES", "4")

    sections = config_snapshot(tmp_path / "missing.yaml", process_started_at=1.0)["sections"]

    for key, value in (
        ("circuit_breaker_threshold", 9),
        ("circuit_breaker_timeout", 12.5),
        ("circuit_breaker_half_open_successes", 4),
    ):
        assert sections["llm"][key] == {
            "value": value,
            "source": "env",
            "editable": False,
            "secret": False,
        }


def test_restart_required_tracks_file_mtime(tmp_path: Path) -> None:
    config = _write_config(tmp_path, "app:\n  port: 8000\n")
    os.utime(config, (1000.0, 1000.0))

    assert config_snapshot(config, process_started_at=2000.0)["restart_required"] is False

    os.utime(config, (3000.0, 3000.0))
    snapshot = config_snapshot(config, process_started_at=2000.0)
    assert snapshot["restart_required"] is True
    assert snapshot["config_file"] == str(config)

    missing = tmp_path / "missing.yaml"
    assert config_snapshot(missing, process_started_at=0.0)["restart_required"] is False


# ─── Writer ───────────────────────────────────────────────────────────────────


def test_write_backs_up_and_parses_back(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path,
        "# top comment keep\n"
        "llm:\n"
        "  # model comment keep\n"
        "  model: old-model  # inline keep\n"
        "  timeout: 60\n"
        "\n"
        "trace:\n"
        "  retention_days: 30\n",
    )
    os.chmod(config, 0o640)
    original_bytes = config.read_bytes()
    safety = tmp_path / "safety"
    changes: dict[str, Any] = {
        "llm.model": "new-model",
        "llm.base_url": "https://example.test",
        "trace.retention_days": 60,
        "tools.allow": ["file_read", "grep"],
    }

    result = apply_config_changes(changes, config_path=config, safety_store_dir=safety)

    backups = sorted((safety / "config-backups").iterdir())
    assert len(backups) == 1
    assert backups[0].read_bytes() == original_bytes
    assert backups[0].name.isascii()
    assert backups[0].name.endswith(".yaml")
    assert backups[0].name.startswith("config.yaml-")

    new_text = config.read_text(encoding="utf-8")
    assert "# top comment keep" in new_text
    assert "# model comment keep" in new_text
    assert "# inline keep" in new_text
    parsed = yaml.safe_load(new_text)
    assert parsed["llm"]["model"] == "new-model"
    assert parsed["llm"]["base_url"] == "https://example.test"
    assert parsed["trace"]["retention_days"] == 60
    assert parsed["tools"]["allow"] == ["file_read", "grep"]
    assert "[file_read, grep]" in new_text

    settings = load_settings(config)
    assert settings.llm.model == "new-model"
    assert settings.llm.base_url == "https://example.test"
    assert settings.trace.retention_days == 60
    assert settings.tools.allow == ["file_read", "grep"]

    assert result["changed"] == list(changes)
    assert result["restart_required"] is True
    assert result["backup"] == str(backups[0])
    assert result["values"]["llm.model"] == "new-model"
    assert result["values"]["trace.retention_days"] == 60
    assert result["values"]["tools.allow"] == ["file_read", "grep"]
    assert config.stat().st_mode & 0o777 == 0o640
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".config.yaml.")]


def test_creates_a_missing_config_file(tmp_path: Path) -> None:
    config = tmp_path / "nested" / "config.yaml"

    result = apply_config_changes(
        {"trace.retention_days": 60},
        config_path=config,
        safety_store_dir=tmp_path / "safety",
    )

    assert config.is_file()
    assert load_settings(config).trace.retention_days == 60
    assert result["restart_required"] is True
    assert result["changed"] == ["trace.retention_days"]


@pytest.mark.parametrize(
    ("changes", "env", "status_code", "code"),
    [
        ({}, {}, 400, "invalid_request"),
        ({"trace": 1}, {}, 400, "invalid_request"),
        ({"trace.": 1}, {}, 400, "invalid_request"),
        ({"trace.unknown": 1}, {}, 400, "invalid_request"),
        ({"llm.api_key": "leak"}, {}, 400, "invalid_request"),
        ({"mqtt.password": "leak"}, {}, 400, "invalid_request"),
        ({"llm.provider": "anthropic"}, {}, 400, "invalid_request"),
        ({"database.url": "postgresql://x/y"}, {}, 400, "invalid_request"),
        ({"app.port": 9999}, {}, 400, "invalid_request"),
        ({"safety.store_dir": "/tmp/x"}, {}, 400, "invalid_request"),
        ({"access.enabled": True}, {}, 400, "invalid_request"),
        ({"trace.retention_days": 60}, {"TRACE_RETENTION_DAYS": "45"}, 409, "env_locked"),
        ({"trace.retention_days": 0}, {}, 422, "validation_error"),
        ({"llm.timeout": -5}, {}, 422, "validation_error"),
        ({"logging.level": "NOPE"}, {}, 422, "validation_error"),
        ({"tools.allow": ["file_read", "evil_tool"]}, {}, 422, "validation_error"),
        ({"tools.allow": "file_read"}, {}, 422, "validation_error"),
        (
            {"trace.retention_days": 60, "llm.api_key": "leak"},
            {},
            400,
            "invalid_request",
        ),
    ],
)
def test_rejected_changes_leave_file_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, Any],
    env: dict[str, str],
    status_code: int,
    code: str,
) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    original = config.read_bytes()
    safety = tmp_path / "safety"
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(ConfigRejected) as rejected:
        apply_config_changes(changes, config_path=config, safety_store_dir=safety)

    assert rejected.value.status_code == status_code
    assert rejected.value.code == code
    assert rejected.value.detail
    assert config.read_bytes() == original
    backups = safety / "config-backups"
    assert not backups.exists() or not list(backups.iterdir())


def test_env_still_wins_after_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    monkeypatch.setenv("MQTT_KEEPALIVE", "42")

    apply_config_changes(
        {"trace.retention_days": 60},
        config_path=config,
        safety_store_dir=tmp_path / "safety",
    )

    assert yaml.safe_load(config.read_text(encoding="utf-8"))["trace"]["retention_days"] == 60
    assert load_settings(config).mqtt.keepalive == 42

    monkeypatch.setenv("TRACE_RETENTION_DAYS", "99")
    assert load_settings(config).trace.retention_days == 99
    snapshot = config_snapshot(config, process_started_at=0.0)
    assert snapshot["sections"]["trace"]["retention_days"] == {
        "value": 99,
        "source": "env",
        "editable": False,
        "secret": False,
    }


def test_write_failure_leaves_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    original = config.read_bytes()

    def _boom(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("cortex.config.writer.os.replace", _boom)

    with pytest.raises(ConfigWriteFailed):
        apply_config_changes(
            {"trace.retention_days": 60},
            config_path=config,
            safety_store_dir=tmp_path / "safety",
        )

    assert config.read_bytes() == original
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".config.yaml.")]


def test_backup_failure_leaves_original(tmp_path: Path) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    original = config.read_bytes()
    safety = tmp_path / "safety"
    safety.write_text("not a directory", encoding="utf-8")

    with pytest.raises(ConfigWriteFailed):
        apply_config_changes(
            {"trace.retention_days": 60},
            config_path=config,
            safety_store_dir=safety,
        )

    assert config.read_bytes() == original


# ─── Routes ───────────────────────────────────────────────────────────────────


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config_path: Path) -> TestClient:
    settings = _settings(tmp_path)
    app = create_api_app(settings)
    app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    monkeypatch.setattr(admin_panel, "get_settings", lambda: settings)
    monkeypatch.setattr(admin_panel, "resolve_config_file", lambda: config_path)
    return TestClient(app)


def test_config_routes_require_bearer_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    client = TestClient(create_api_app(_settings(tmp_path)))

    for headers in (
        {},
        {"Authorization": "Bearer not-a-real-token"},
        {"Authorization": "Basic abc"},
    ):
        for method, kwargs in (
            ("GET", {}),
            ("PUT", {"json": {"changes": {"trace.retention_days": 60}}}),
        ):
            response = client.request(method, "/admin/config", headers=headers, **kwargs)
            assert response.status_code == 401, (method, headers, response.text)
            body = response.json()
            assert "sections" not in body
            assert "config_file" not in body
    assert config.read_bytes() == b"trace:\n  retention_days: 30\n"


def test_admin_config_get_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    client = _client(tmp_path, monkeypatch, config)

    response = client.get("/admin/config", headers=_ROUTE_HEADERS)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["config_file"] == str(config)
    assert isinstance(body["restart_required"], bool)
    assert body["sections"]["trace"]["retention_days"] == {
        "value": 30,
        "source": "file",
        "editable": True,
        "secret": False,
    }
    assert body["sections"]["llm"]["api_key"]["value"] is None
    assert "test-secret-key" not in response.text


def test_admin_config_put_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    client = _client(tmp_path, monkeypatch, config)

    response = client.put(
        "/admin/config",
        headers=_ROUTE_HEADERS,
        json={"changes": {"trace.retention_days": 60}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["config_file"] == str(config)
    assert body["changed"] == ["trace.retention_days"]
    assert body["restart_required"] is True
    assert body["backup"].endswith(".yaml")
    assert Path(body["backup"]).is_file()
    assert body["values"] == {"trace.retention_days": 60}
    assert load_settings(config).trace.retention_days == 60


def test_admin_config_put_error_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(tmp_path, "trace:\n  retention_days: 30\n")
    original = config.read_bytes()
    client = _client(tmp_path, monkeypatch, config)

    empty = client.put("/admin/config", headers=_ROUTE_HEADERS, json={"changes": {}})
    assert empty.status_code == 400
    assert empty.json()["detail"]["error"] == "invalid_request"
    assert config.read_bytes() == original

    unknown = client.put(
        "/admin/config",
        headers=_ROUTE_HEADERS,
        json={"changes": {"trace.unknown": 1}},
    )
    assert unknown.status_code == 400
    assert unknown.json()["detail"]["error"] == "invalid_request"
    assert config.read_bytes() == original

    monkeypatch.setenv("TRACE_RETENTION_DAYS", "45")
    locked = client.put(
        "/admin/config",
        headers=_ROUTE_HEADERS,
        json={"changes": {"trace.retention_days": 60}},
    )
    assert locked.status_code == 409
    assert locked.json()["detail"]["error"] == "env_locked"
    assert config.read_bytes() == original
    monkeypatch.delenv("TRACE_RETENTION_DAYS")

    invalid = client.put(
        "/admin/config",
        headers=_ROUTE_HEADERS,
        json={"changes": {"llm.timeout": -5}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["error"] == "validation_error"
    assert config.read_bytes() == original

    def _fail(*args: Any, **kwargs: Any) -> Any:
        raise ConfigWriteFailed("disk full")

    monkeypatch.setattr(admin_panel, "apply_config_changes", _fail)
    failed = client.put(
        "/admin/config",
        headers=_ROUTE_HEADERS,
        json={"changes": {"trace.retention_days": 60}},
    )
    assert failed.status_code == 500
    assert failed.json()["detail"] == {"error": "write_failed", "detail": "disk full"}
    assert config.read_bytes() == original


def test_admin_page_includes_config_view(tmp_path: Path) -> None:
    client = TestClient(create_api_app(_settings(tmp_path)))
    html = client.get("/admin").text

    for marker in (
        'id="view-config"',
        'id="config-sections"',
        "/admin/config",
        "Configurazione",
        "Salva",
        "riavvio richiesto",
        "dotenv",
        "default",
        "env",
        "file",
        "Nessuna sezione",
        "textContent",
    ):
        assert marker in html, marker
    assert "innerHTML" not in html
    assert "Questa vista arriverà con il ticket #247" not in html
