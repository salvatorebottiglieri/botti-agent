"""``load_settings``: YAML section → composed model (issue #35).

L2 — precedence ``env > YAML > .env > default`` (ADR-0019, fixing #125).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from cortex.config.app import AppSettings
from cortex.config.database import DatabaseSettings
from cortex.config.llm import LLMSettings
from cortex.config.loader import _SETTINGS_SECTIONS, load_settings, resolve_config_file
from cortex.config.logging import LoggingSettings
from cortex.config.models import Settings
from cortex.config.mqtt import MQTTSettings
from cortex.config.trace import TraceSettings


@pytest.fixture(autouse=True)
def _hermetic_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Run every loader test from an empty directory so neither the developer's
    ``.env`` nor the repository ``config.yaml`` can leak into an assertion.

    Tests pass ``config_path`` explicitly.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LLM_API_KEY", "loader-test-key")


def _write_config(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(body, encoding="utf-8")
    return path


class TestPrecedence:
    """L2 — negation: the YAML section beats the exported env var, or a
    default beats the YAML value."""

    def test_env_beats_yaml(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _write_config(tmp_path, "llm:\n  model: yaml-model\napp:\n  port: 8123\n")
        monkeypatch.setenv("LLM_MODEL", "env-model")
        monkeypatch.setenv("APP_PORT", "9999")

        settings = load_settings(config)

        assert settings.llm.model == "env-model"
        assert settings.app.port == 9999

    def test_yaml_beats_default(self, tmp_path: Path) -> None:
        config = _write_config(tmp_path, "database:\n  pool_min_size: 9\n")

        settings = load_settings(config)

        assert settings.database.db_pool_min_size == 9
        assert settings.database.db_pool_min_size != DatabaseSettings.model_fields[
            "db_pool_min_size"
        ].default

    def test_yaml_beats_dotenv(self, tmp_path: Path) -> None:
        """``.env`` keeps its rank below the YAML section (ADR-0019)."""
        (tmp_path / ".env").write_text("LLM_MODEL=dotenv-model\n", encoding="utf-8")
        config = _write_config(tmp_path, "llm:\n  model: yaml-model\n")

        settings = load_settings(config)

        assert settings.llm.model == "yaml-model"

    def test_env_beats_default_when_yaml_is_silent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = _write_config(tmp_path, "database:\n  url: postgresql://yaml/db\n")
        monkeypatch.setenv("APP_PORT", "9999")

        settings = load_settings(config)

        assert settings.app.port == 9999

    def test_unresolved_env_ref_falls_back_to_env_var(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``${VAR}`` whose variable is unset is dropped, so the environment
        variable of the same name (or the default) applies."""
        config = _write_config(tmp_path, "llm:\n  base_url: ${CORTEX_TEST_UNSET_REF}\n")
        monkeypatch.setenv("LLM_BASE_URL", "https://env.example")

        settings = load_settings(config)

        assert settings.llm.base_url == "https://env.example"

    def test_unresolved_env_ref_falls_back_to_default(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = _write_config(tmp_path, "llm:\n  base_url: ${CORTEX_TEST_UNSET_REF}\n")
        monkeypatch.delenv("LLM_BASE_URL", raising=False)

        settings = load_settings(config)

        assert settings.llm.base_url == LLMSettings.model_fields["base_url"].default

    def test_resolved_env_ref_is_used(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _write_config(tmp_path, "llm:\n  api_key: ${CORTEX_TEST_KEY}\n")
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        monkeypatch.setenv("CORTEX_TEST_KEY", "resolved-key")

        settings = load_settings(config)

        assert settings.llm.api_key.get_secret_value() == "resolved-key"


class TestSectionMapping:
    """Every YAML section lands in its slice, with the YAML key names of
    ``config.yaml`` unchanged (a user-facing contract)."""

    def test_all_sections_map_to_their_slice(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The env var outranks the YAML section (ADR-0019), so the module
        # fixture's key must not compete with the YAML-supplied one.
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        config = _write_config(
            tmp_path,
            """
database:
  url: postgresql://yaml/db
  pool_min_size: 2
  pool_max_size: 8
  pool_timeout: 12
llm:
  provider: openai
  api_key: yaml-key
  model: yaml-model
  base_url: https://yaml.example
  timeout: 21
mqtt:
  broker_url: mqtt://yaml:1883
  username: yaml-user
  keepalive: 33
  reconnect_interval: 4
app:
  host: 10.0.0.1
  port: 7100
  reload: true
  workers: 2
trace:
  sidecar_url: http://yaml:5005
  sidecar_timeout_s: 3.5
  retention_days: 5
logging:
  level: ERROR
  format: json
  include_trace_id: false
""",
        )

        settings = load_settings(config)

        assert settings.database.database_url == "postgresql://yaml/db"
        assert settings.database.db_pool_min_size == 2
        assert settings.database.db_pool_max_size == 8
        assert settings.database.db_pool_timeout == 12

        assert settings.llm.provider == "openai"
        assert settings.llm.api_key.get_secret_value() == "yaml-key"
        assert settings.llm.model == "yaml-model"
        assert settings.llm.base_url == "https://yaml.example"
        assert settings.llm.timeout == 21

        assert settings.mqtt.broker_url == "mqtt://yaml:1883"
        assert settings.mqtt.username == "yaml-user"
        assert settings.mqtt.keepalive == 33
        assert settings.mqtt.reconnect_interval == 4

        assert settings.app.host == "10.0.0.1"
        assert settings.app.port == 7100
        assert settings.app.reload is True
        assert settings.app.workers == 2

        assert settings.trace.sidecar_url == "http://yaml:5005"
        assert settings.trace.sidecar_timeout_s == 3.5
        assert settings.trace.retention_days == 5

        assert settings.logging.level == "ERROR"
        assert settings.logging.format == "json"
        assert settings.logging.include_trace_id is False

    def test_unsupported_section_key_is_ignored(self, tmp_path: Path) -> None:
        config = _write_config(tmp_path, "database:\n  url: postgresql://yaml/db\n  nope: 1\n")

        settings = load_settings(config)

        assert settings.database.database_url == "postgresql://yaml/db"

    def test_defaults_apply_without_a_config_file(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The Docker path: no ``config.yaml`` in the image, so the environment
        is the only source."""
        monkeypatch.setenv("DATABASE_URL", "postgresql://docker/db")
        monkeypatch.setenv("MQTT_BROKER_URL", "mqtt://docker:1883")

        settings = load_settings()

        assert settings.database.database_url == "postgresql://docker/db"
        assert settings.mqtt.broker_url == "mqtt://docker:1883"
        assert settings.logging.level == LoggingSettings.model_fields["level"].default
        assert settings.app.port == AppSettings.model_fields["port"].default
        assert settings.trace.retention_days == TraceSettings.model_fields["retention_days"].default
        assert settings.mqtt.client_id_prefix == MQTTSettings.model_fields[
            "client_id_prefix"
        ].default

    def test_missing_api_key_still_fails_loudly(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A config file without the secret does not make the secret optional."""
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        config = _write_config(tmp_path, "llm:\n  model: yaml-model\n")

        with pytest.raises(ValidationError, match="api_key"):
            load_settings(config)


class TestSectionList:
    """F-E: the loader's section list and the composed root must stay in sync.

    Negation: a slice added to ``Settings`` without a matching
    ``_SETTINGS_SECTIONS`` entry is silently never fed its YAML section; a stale
    entry is dead configuration surface. Pinned against the private tuple on
    purpose — it *is* the correspondence under test.
    """

    def test_root_fields_and_sections_match_one_to_one(self) -> None:
        root_slices = set(Settings.model_fields) - {"version"}

        assert root_slices == set(_SETTINGS_SECTIONS)


class TestResolveConfigFile:
    """``CONFIG_FILE`` wins; otherwise the extended search order applies."""

    def _home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.delenv("CONFIG_FILE", raising=False)
        return home

    def test_config_file_env_wins_and_expands_user(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = self._home(tmp_path, monkeypatch)
        (tmp_path / "config.yaml").write_text("app:\n  port: 8001\n", encoding="utf-8")
        monkeypatch.setenv("CONFIG_FILE", "~/custom/config.yaml")

        assert resolve_config_file() == home / "custom" / "config.yaml"

    def test_search_order_cwd_then_cortex_home_then_botticello(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = self._home(tmp_path, monkeypatch)
        botticello = home / ".config" / "botticello" / "config.yaml"
        botticello.parent.mkdir(parents=True)
        botticello.write_text("app:\n  port: 8002\n", encoding="utf-8")
        assert resolve_config_file() == botticello

        cortex = home / ".config" / "cortex" / "config" / "config.yaml"
        cortex.parent.mkdir(parents=True)
        cortex.write_text("app:\n  port: 8003\n", encoding="utf-8")
        assert resolve_config_file() == cortex

        cwd = tmp_path / "config.yaml"
        cwd.write_text("app:\n  port: 8004\n", encoding="utf-8")
        assert resolve_config_file() == cwd

    def test_returns_none_when_no_candidate_exists(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._home(tmp_path, monkeypatch)

        assert resolve_config_file() is None

    def test_load_settings_uses_config_file_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._home(tmp_path, monkeypatch)
        override = tmp_path / "elsewhere.yaml"
        override.write_text("app:\n  port: 8123\n", encoding="utf-8")
        monkeypatch.setenv("CONFIG_FILE", str(override))

        settings = load_settings()

        assert settings.app.port == 8123
