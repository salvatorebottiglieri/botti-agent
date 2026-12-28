"""The deployment's half of the trust boundary (#120 T4, ADR-0027).

Static checks over `docker-compose.yml` and `Dockerfile`. The boundary has two
halves and neither is a Python module: the container runs as the host user with
no capabilities and a read-only root filesystem (so a manipulated container has
little to escalate with), and the host access sidecar's socket and token are the
only host paths it receives — read-only. The policy file is the sidecar's: it
never reaches the app. The one-shot that prepares the token's directory does see
that directory (ADR-0029), which is why it is pinned here as the only service
allowed to, and as one-shot.

A compose file is only as true as the next edit; these assertions are what keeps
the next edit honest. `docker compose config -q` is the other half of the check —
it validates the file with compose's own parser, no daemon needed — and it runs in
the `guards` job of CI; this suite asserts the file's shape, not its parse.

The build context is the same boundary's other direction (#214): `.dockerignore`
decides what leaves this machine for the daemon, and a context that still
carries `.git` or `.venv` ships history and the venv's wheels to every build. The
checks below read the ignore file the way Docker's own matcher does, so the file
and the assertions cannot drift apart.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parents[2]
COMPOSE = ROOT / "docker-compose.yml"
DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"

#: One uid/gid knob, used by `user:`, the build args and the one-shot chowns.
APP_USER = "${UID_ARG:-1000}:${GID_ARG:-1000}"

#: The sidecar's two mounts: the socket directory and the token file, both read-only.
SOCKET_MOUNT = "${XDG_RUNTIME_DIR:-/run/user/1000}/cortex:/run/cortex:ro"
TOKEN_MOUNT = "${HOME}/.config/cortex/access-token:/run/cortex/access-token:ro"

#: Where the audit trail lives by default (`$XDG_STATE_HOME`, else the home).
AUDIT_DIR = "${HOME}/.local/state/cortex"

#: A stand-in host home, so mount sources can be compared as paths.
HOST_HOME = "/host/home"

ROOT_USERS = {"0", "0:0", "root", "root:root"}

#: What must never reach the daemon: history, the local venv, tool caches, local state.
BUILD_CONTEXT_JUNK = [
    ".git",
    ".git/config",
    ".venv",
    ".venv/bin/python",
    "__pycache__/x.pyc",
    ".pytest_cache/x",
    ".ruff_cache/x",
    ".mypy_cache/x",
    "src/cortex/__pycache__/x.pyc",
    "cortex.sqlite",
    "cortex.db",
    "data/local.sqlite",
]


def _compose() -> dict[str, Any]:
    """The compose document, as compose itself reads it (no interpolation)."""
    document = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert isinstance(document, dict), "docker-compose.yml must be a mapping"
    return document


def _service(name: str) -> dict[str, Any]:
    services = _compose().get("services") or {}
    assert name in services, f"docker-compose.yml has no `{name}` service"
    service: dict[str, Any] = services[name]
    return service


def _mounts(service: dict[str, Any]) -> list[str]:
    """Every mount of a service as `source:target[:ro]`, short or long syntax."""
    mounts: list[str] = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, str):
            mounts.append(volume)
            continue
        entry = f"{volume.get('source', '')}:{volume.get('target', '')}"
        if volume.get("read_only"):
            entry += ":ro"
        mounts.append(entry)
    return mounts


def _environment(service: dict[str, Any]) -> dict[str, str]:
    environment = service.get("environment") or {}
    if isinstance(environment, list):
        return dict(item.split("=", 1) for item in environment)
    return {str(key): str(value) for key, value in environment.items()}


def _dockerfile_lines() -> list[str]:
    """The Dockerfile's instructions, comments and blank lines dropped."""
    lines = []
    for raw in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def test_the_app_runs_as_the_host_user_not_root():
    """`user:` is the host uid/gid, never root, and the build takes the same args."""
    service = _service("cortex")
    user = str(service.get("user", "")).strip()

    assert user, "the `cortex` service must name `user:` (it otherwise runs as root)"
    assert user not in ROOT_USERS, f"the app runs as root: user: {user!r}"
    assert user == APP_USER, f"the app user must be the host uid/gid, got {user!r}"

    build_args = (service.get("build") or {}).get("args") or {}
    assert str(build_args.get("UID_ARG")) == "${UID_ARG:-1000}", build_args
    assert str(build_args.get("GID_ARG")) == "${GID_ARG:-1000}", build_args


def test_the_app_has_no_capabilities_and_cannot_gain_them():
    """`cap_drop: ALL` and `no-new-privileges` — nothing to escalate with."""
    service = _service("cortex")

    dropped = {str(cap).upper() for cap in service.get("cap_drop") or []}
    assert "ALL" in dropped, f"cap_drop must contain ALL, got {service.get('cap_drop')!r}"

    security_opt = {str(option).strip() for option in service.get("security_opt") or []}
    assert "no-new-privileges:true" in security_opt, security_opt


def test_the_root_filesystem_is_read_only_with_the_tmpfs_the_app_needs():
    """A read-only rootfs, plus `/tmp` for the files the app must create."""
    service = _service("cortex")

    assert service.get("read_only") is True, "the root filesystem must be read-only"

    tmpfs = {str(entry).split(":")[0] for entry in service.get("tmpfs") or []}
    assert "/tmp" in tmpfs, f"the app needs a writable /tmp, got {tmpfs!r}"


def test_the_app_can_still_write_the_mosquitto_config_and_the_safety_store():
    """The two writes the app makes are on mounts that stay writable."""
    mounts = _mounts(_service("cortex"))

    mosquitto = [mount for mount in mounts if mount.startswith("mosquitto_config:")]
    assert mosquitto, f"the mosquitto config volume is not mounted: {mounts}"
    assert not all(mount.endswith(":ro") for mount in mosquitto), mosquitto

    safety = [mount for mount in mounts if ":/var/lib/cortex/safety" in mount]
    assert safety, f"the host safety store is not mounted: {mounts}"
    assert not all(mount.endswith(":ro") for mount in safety), safety


def test_the_sidecar_socket_and_token_are_mounted_read_only():
    """The container receives the socket directory and the token, nothing else."""
    mounts = _mounts(_service("cortex"))

    assert SOCKET_MOUNT in mounts, f"the sidecar socket mount is missing: {mounts}"
    assert TOKEN_MOUNT in mounts, f"the sidecar token mount is missing: {mounts}"
    for mount in (SOCKET_MOUNT, TOKEN_MOUNT):
        assert mount.endswith(":ro"), f"{mount} must be read-only"


def test_the_policy_never_enters_the_app():
    """No mount names the policy; only the token one-shot may mount the directory.

    `~/.config/cortex` holds the token the one-shot must create, so it reaches
    that container (ADR-0029). The widening stays narrow: the one that runs the
    shipped script and nothing else, and it must stay one-shot. The app itself
    never sees the directory, so the policy still never reaches it.
    """
    document = _compose()

    for name, service in (document.get("services") or {}).items():
        for mount in _mounts(service):
            source = mount.split(":/", 1)[0]
            assert "access-policy" not in mount, f"{name} mounts the policy: {mount}"
            # Mounting the directory would carry the policy with it.
            if not source.rstrip("/").endswith(".config/cortex"):
                continue
            assert any(
                str(part).endswith("access-paths.sh") for part in service.get("command") or []
            ), f"{name} mounts the whole config directory without being the init: {mount}"
            assert str(service.get("restart")) == "no", (
                f"{name} mounts the config directory and is not one-shot: "
                f"restart: {service.get('restart')!r}"
            )
            assert "profiles" not in service, (
                f"{name} mounts the config directory behind a profile: {service['profiles']}"
            )


def test_the_config_file_is_seeded_before_the_app_starts():
    """A one-shot seeds the host config directory; the app waits and mounts it rw."""
    service = _service("config-file")
    mounts = _mounts(service)

    assert str(service.get("user", "")).strip() in ROOT_USERS, service.get("user")
    assert str(service.get("restart")) == "no", f"restart: {service.get('restart')!r}"
    assert "profiles" not in service, f"the one-shot is hidden: {service['profiles']}"

    assert "${HOME}/.config/cortex/config:/config" in mounts, mounts
    seed = [mount for mount in mounts if mount.startswith("./config.yaml:")]
    assert seed == ["./config.yaml:/seed-config.yaml:ro"], mounts

    script = [mount for mount in mounts if mount.startswith("./docker/config-file.sh:")]
    assert script, f"the one-shot does not mount its script: {mounts}"
    assert script[0].endswith(":ro"), script[0]
    target = script[0].split(":")[1]
    command = [str(part) for part in service.get("command") or []]
    assert target in command, f"the one-shot does not run {target}: {command}"

    environment = _environment(service)
    assert environment.get("UID_ARG") == "${UID_ARG:-1000}", environment
    assert environment.get("GID_ARG") == "${GID_ARG:-1000}", environment

    app = _service("cortex")
    app_mounts = _mounts(app)
    assert "${HOME}/.config/cortex/config:/var/lib/cortex/config:rw" in app_mounts, app_mounts
    assert _environment(app).get("CONFIG_FILE") == "/var/lib/cortex/config/config.yaml"

    depends_on = app.get("depends_on") or {}
    assert depends_on.get("config-file", {}).get("condition") == (
        "service_completed_successfully"
    ), f"the app does not wait for the config one-shot: {depends_on}"


def test_the_ntfy_service_exists_behind_a_host_port_and_mounts_its_config():
    """ADR-0034: self-hosted ntfy, config mounted read-only, port like Cortex's."""
    service = _service("ntfy")

    assert service.get("image") == "binwiederhier/ntfy:v2.11.0", service.get("image")
    assert str(service.get("container_name")) == "cortex-ntfy"
    command = service.get("command")
    command_text = " ".join(str(part) for part in command) if isinstance(command, list) else str(command)
    assert "serve" in command_text, f"ntfy must run `serve`: {command!r}"
    assert "./docker/ntfy/server.yml:/etc/ntfy/server.yml:ro" in _mounts(service), _mounts(
        service
    )
    assert "${NTFY_HOST_PORT:-8090}:80" in [str(port) for port in service.get("ports") or []], (
        service.get("ports")
    )


def test_the_ntfy_config_file_parses_as_yaml():
    import yaml

    config = yaml.safe_load((ROOT / "docker" / "ntfy" / "server.yml").read_text(encoding="utf-8"))

    assert isinstance(config, dict), config
    assert config.get("listen-http") == ":80", config
    assert config.get("behind-proxy") is False, config


def test_cortex_does_not_wait_for_ntfy_and_no_google_service_is_added():
    """Notifications are hints: the app must start without ntfy (ADR-0034, D13)."""
    cortex = _service("cortex")

    assert "ntfy" not in (cortex.get("depends_on") or {})
    text = COMPOSE.read_text(encoding="utf-8").lower()
    for forbidden in ("google", "fcm", "firebase", "google-services"):
        assert forbidden not in text, f"docker-compose.yml mentions {forbidden!r}"


def test_the_image_does_not_bake_a_config_file():
    """The config is host-owned: no Dockerfile COPY may carry it into the image."""
    assert not [
        source for source in _copy_sources() if Path(source).name.startswith("config")
    ], _copy_sources()


def test_the_access_paths_are_prepared_before_the_app_starts():
    """The one-shot hands both host paths over, and the app waits for it."""
    service = _service("access-paths")
    mounts = _mounts(service)

    # A non-root init cannot hand over a directory Docker created as root.
    assert str(service.get("user", "")).strip() in ROOT_USERS, service.get("user")
    assert str(service.get("restart")) == "no", f"restart: {service.get('restart')!r}"
    assert "profiles" not in service, f"the one-shot is hidden: {service['profiles']}"

    # The shipped script, mounted read-only, is what it runs.
    script = [mount for mount in mounts if mount.startswith("./docker/access-paths.sh:")]
    assert script, f"the one-shot does not mount its script: {mounts}"
    assert script[0].endswith(":ro"), script[0]
    target = script[0].split(":")[1]
    command = [str(part) for part in service.get("command") or []]
    assert target in command, f"the one-shot does not run {target}: {command}"

    # Both host paths, read-write: this is the process that prepares them.
    for mount in (
        "${HOME}/.config/cortex:/config",
        "${XDG_RUNTIME_DIR:-/run/user/1000}/cortex:/run/cortex",
    ):
        assert mount in mounts, f"the one-shot does not mount {mount}: {mounts}"

    depends_on = _service("cortex").get("depends_on") or {}
    assert depends_on.get("access-paths", {}).get("condition") == (
        "service_completed_successfully"
    ), f"the app does not wait for the access paths: {depends_on}"


def test_no_mount_reaches_the_audit_trail():
    """The trail is the host's evidence, so the container must not be able to touch it.

    The safety store (``${HOME}/.local/share/cortex``) is mounted read-write at
    ``/var/lib/cortex/safety``; a trail under it would be readable, appendable,
    truncatable and replaceable by the component the sidecar does not trust.
    """
    audit_dir = Path(AUDIT_DIR.replace("${HOME}", HOST_HOME))

    for name, service in (_compose().get("services") or {}).items():
        for mount in _mounts(service):
            source = mount.split(":", 1)[0].replace("${HOME}", HOST_HOME).rstrip("/")
            if not source.startswith("/"):
                continue  # a named volume or a repo path, not a host directory
            assert not audit_dir.is_relative_to(source), (
                f"{name} mounts {source}, which covers the audit trail at {audit_dir}"
            )


def test_the_access_switches_default_off():
    """Off unless asked: the four filesystem tools keep running locally."""
    environment = _environment(_service("cortex"))

    assert environment.get("ACCESS_ENABLED") == "${ACCESS_ENABLED:-false}", environment
    assert environment.get("ACCESS_SOCKET") == "/run/cortex/access.sock", environment
    assert environment.get("ACCESS_TOKEN_FILE") == "/run/cortex/access-token", environment


def test_the_root_owned_volumes_are_chowned_before_the_app_starts():
    """A one-shot init hands the mosquitto config volume to the app user."""
    services = _compose().get("services") or {}

    chowns = {
        name: service
        for name, service in services.items()
        if "chown" in " ".join(str(part) for part in service.get("command") or [])
        and any(mount.startswith("mosquitto_config:") for mount in _mounts(service))
    }
    assert len(chowns) == 1, f"expected one mosquitto config chown, got {sorted(chowns)}"

    (name, service), = chowns.items()
    command = " ".join(str(part) for part in service.get("command") or [])
    assert APP_USER in command, f"{name} does not chown to the app user: {command}"

    depends_on = _service("cortex").get("depends_on") or {}
    assert depends_on.get(name, {}).get("condition") == "service_completed_successfully", (
        f"the app must wait for {name} to finish"
    )

    # The safety store's init was there before this ticket; it must stay.
    safety = services.get("safety-store") or {}
    assert "chown" in " ".join(str(part) for part in safety.get("command") or []), safety
    assert (depends_on.get("safety-store") or {}).get("condition") == (
        "service_completed_successfully"
    ), depends_on


def _ignore_patterns() -> list[str]:
    """`.dockerignore`'s patterns, comments and blank lines dropped."""
    return [
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


#: Docker's glob tokens; `**/` spans zero or more directories, `*` and `?` do not.
_TOKENS = re.compile(r"\*\*/|\*\*|\*|\?|.", re.DOTALL)
_TRANSLATION = {"**/": r"(?:.*/)?", "**": r".*", "*": r"[^/]*", "?": r"[^/]"}


def _pattern_matches(pattern: str, path: str) -> bool:
    """Docker's match on a `/`-separated path: `**/__pycache__` also matches the root."""
    pattern = pattern.removeprefix("!").strip("/")
    expression = "".join(
        _TRANSLATION.get(token, re.escape(token)) for token in _TOKENS.findall(pattern)
    )
    return re.fullmatch(expression, path.strip("/")) is not None


def _ancestors(path: str) -> list[str]:
    """The path and each of its parents, root first (`a/b/c` -> `a`, `a/b`, `a/b/c`)."""
    parts = path.strip("/").split("/")
    return ["/".join(parts[:depth]) for depth in range(1, len(parts) + 1)]


def _excluded(path: str) -> bool:
    """Docker's rule: the last pattern matching the path or one of its parents wins."""
    excluded = False
    for pattern in _ignore_patterns():
        if any(_pattern_matches(pattern, parent) for parent in _ancestors(path)):
            excluded = not pattern.startswith("!")
    return excluded


def _copy_sources() -> list[str]:
    """The sources of the Dockerfile's COPY instructions, as context-relative paths."""
    sources: list[str] = []
    for line in _dockerfile_lines():
        if not line.upper().startswith("COPY "):
            continue
        operands = [operand for operand in line.split()[1:] if not operand.startswith("--")]
        sources.extend(operands[:-1])  # the last operand is the destination
    return sources


def test_the_ignore_file_exists_and_is_not_empty():
    """No `.dockerignore` means the whole working tree is the build context."""
    assert DOCKERIGNORE.is_file(), "there is no .dockerignore, so `docker build` sends .git/.venv"
    assert _ignore_patterns(), ".dockerignore has no patterns: it excludes nothing"


def test_the_build_context_carries_no_history_venv_cache_or_local_database():
    """The context is the image's input, not a copy of the developer's working tree."""
    leaked = [path for path in BUILD_CONTEXT_JUNK if not _excluded(path)]
    assert not leaked, f"the build context would still carry {leaked}"


def test_the_ignore_file_covers_every_source_the_dockerfile_copies():
    """Deny-by-default is only safe if the allowlist covers what the build copies."""
    sources = _copy_sources()
    assert sources, "the Dockerfile has no COPY instruction to check against"

    for source in sources:
        path = source.rstrip("/")
        assert not _excluded(path), f"the context drops {path!r}, which the Dockerfile copies"

        directory = ROOT / path
        if not directory.is_dir():
            continue
        dropped = [
            candidate.relative_to(ROOT).as_posix()
            for candidate in directory.rglob("*")
            if candidate.is_file()
            and "__pycache__" not in candidate.parts
            and _excluded(candidate.relative_to(ROOT).as_posix())
        ]
        assert not dropped, f"the context drops files under {path!r}: {dropped[:5]}"


def test_the_dockerfile_creates_the_user_from_the_args_and_ends_non_root():
    """The image bakes the uid/gid in and switches to it for good."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    lines = _dockerfile_lines()

    assert "ARG UID_ARG=1000" in text, "UID_ARG build arg missing"
    assert "ARG GID_ARG=1000" in text, "GID_ARG build arg missing"
    assert re.search(r"\bgroupadd\b[^\n]*\$\{?GID_ARG\}?", text), (
        "the group is not created from GID_ARG"
    )
    assert re.search(r"\buseradd\b[^\n]*\$\{?UID_ARG\}?", text), (
        "the user is not created from UID_ARG"
    )
    assert "PYTHONDONTWRITEBYTECODE=1" in text, (
        "a read-only rootfs cannot hold __pycache__; set PYTHONDONTWRITEBYTECODE"
    )

    last_user = next(
        (line for line in reversed(lines) if line.upper().startswith("USER ")), None
    )
    assert last_user is not None, "the Dockerfile has no USER directive"
    assert last_user == lines[-1], (
        f"the Dockerfile ends with {lines[-1]!r}; the last USER must come last"
    )
    user = last_user.split(None, 1)[1].strip()
    assert user in {"${UID_ARG}:${GID_ARG}", "$UID_ARG:$GID_ARG"}, user
    assert "root" not in user and not user.startswith("0"), user
