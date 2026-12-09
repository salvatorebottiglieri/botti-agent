"""Host access sidecar settings slice (ADR-0025, issue #203).

Deny by default: ``enabled`` is ``False``, which is today's wiring — the four
filesystem tools keep executing locally through ``DefaultToolExecutor``. Turning
it on only hands those four calls to the host sidecar; it cannot widen what the
host-side policy allows.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import SettingsConfigDict

from cortex.config.base import CortexSettings


class HostAccessSettings(CortexSettings):
    """Container-side sidecar settings (env namespace ``ACCESS_``).

    ``enabled=False`` (the default) leaves the composition root exactly as it
    was before host access existed. ``socket`` is the Unix socket the sidecar
    serves on; ``base_url`` selects the loopback TCP fallback instead;
    ``token_file`` is the install token mounted read-only from the host.
    """

    model_config = SettingsConfigDict(env_prefix="ACCESS_")

    enabled: bool = Field(
        default=False,
        description="Send the four filesystem tools to the host sidecar; "
        "false keeps the local executor (today's wiring)",
    )
    socket: str = Field(
        default="/run/cortex/access.sock",
        description="Unix socket the host sidecar serves on",
    )
    base_url: str | None = Field(
        default=None,
        description="Loopback TCP fallback (e.g. http://127.0.0.1:8787) "
        "used instead of the socket",
    )
    token_file: str = Field(
        default="/run/cortex/access-token",
        description="Install token file, mounted read-only from the host",
    )
    timeout_seconds: float = Field(
        default=30.0,
        description="Per-request timeout for a host tool call",
    )
    consent_ttl_seconds: float = Field(
        default=900.0,
        description="How long a pending consent stays answerable",
    )
