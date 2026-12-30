"""Contract tests for the Cortex web console (#290 / #291).

These tests pin the server surface (``/console`` shell, assets, CSP, SPA
fallback, no data/token in the shell, legacy ``/ui`` and ``/admin`` unchanged)
and the cross-language mirrors between the browser client and the repository's
own sources (``CONSENT_OPTIONS`` in ``cortex.shared.access`` and the design
tokens in ``mobile/lib/design/tokens.dart``).  They also pin the read-only,
single-conversation, no-policy and voice-placeholder boundaries, and check that
every Vitest test named in ``docs/specs/web-console.md`` § Traceability exists.

All HTTP assertions drive the real FastAPI app; only the static console bundle
is read from the repository.  Nothing here touches Postgres or the network.
"""

from __future__ import annotations

import ast
import math
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient

from cortex.api.main import create_api_app
from cortex.shared.access import CONSENT_OPTIONS

ROOT = Path(__file__).resolve().parents[3]
SPEC = ROOT / "docs" / "specs" / "web-console.md"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
WEB = ROOT / "web"
WEB_SRC = WEB / "src"
STATIC_DIR = ROOT / "src" / "cortex" / "api" / "static"
BUNDLE = STATIC_DIR / "console"
TOKENS_DART = ROOT / "mobile" / "lib" / "design" / "tokens.dart"
TOKENS_CSS = WEB_SRC / "design" / "tokens.css"
MIGRATIONS = ROOT / "migrations"

EXPECTED_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'"
)

COLOR_ROLES = {
    "canvas": "--canvas",
    "surface": "--surface",
    "surfaceRaised": "--raised",
    "outline": "--outline",
    "textPrimary": "--text",
    "textSecondary": "--text2",
    "textMuted": "--muted",
    "accent": "--accent",
    "accentStrong": "--accent-strong",
    "accentSoft": "--accent-soft",
    "onAccent": "--on-accent",
    "success": "--success",
    "warning": "--warning",
    "danger": "--danger",
    "neutral": "--neutral",
}

EXPECTED_MIGRATIONS = {
    "001_initial.sql",
    "002_sessions.sql",
    "003_facts.sql",
    "004_sessions.sql",
    "005_api_and_minions.sql",
    "006_message_tool_call_id.sql",
    "007_traces.sql",
    "008_rules.sql",
    "009_embeddings.sql",
    "010_evidence.sql",
    "011_queued_feedback.sql",
    "012_bn_cpts.sql",
    "013_push_subscriptions.sql",
    "014_sessionless_conversation.sql",
}

EXPECTED_CORTEX_PACKAGES = {
    "agentic",
    "api",
    "config",
    "db",
    "eval",
    "events",
    "execution",
    "goals",
    "hostaccess",
    "interaction",
    "learning",
    "llm",
    "logging",
    "memory",
    "minions",
    "notifications",
    "observability",
    "rules",
    "safety",
    "services",
    "sessions",
    "shared",
    "tools",
    "trace",
    "validation",
}

SOURCE_SUFFIXES = {".ts", ".tsx", ".css"}
WEB_TEST_ENTRY = re.compile(
    r'`(?P<path>web/src/[^`]+\.test\.tsx?)`\s+—\s+"(?P<name>[^"]+)"'
)
WEB_TEST_CALL = re.compile(r'\b(?:it|test)\s*\(\s*(["\'])(?P<name>.+?)\1')


def _source(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(ROOT)} does not exist"
    return path.read_text(encoding="utf-8")


def _client() -> TestClient:
    settings = MagicMock()
    settings.version = "0.1.0"
    return TestClient(create_api_app(settings))


def _web_files(*, include_tests: bool = False) -> list[Path]:
    assert WEB_SRC.is_dir(), "web/src does not exist"
    files = [
        path
        for path in sorted(WEB_SRC.rglob("*"))
        if path.is_file() and path.suffix in SOURCE_SUFFIXES
    ]
    if not include_tests:
        files = [
            path
            for path in files
            if not re.search(r"\.test\.tsx?$", path.name)
        ]
    return files


def _web_source_texts(*, include_tests: bool = False) -> dict[str, str]:
    return {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in _web_files(include_tests=include_tests)
    }


def _bundle_files() -> list[Path]:
    assert BUNDLE.is_dir(), "src/cortex/api/static/console does not exist"
    files = sorted(path for path in BUNDLE.rglob("*") if path.is_file())
    assert files, "the committed console bundle is empty"
    return files


def _bundle_text() -> str:
    parts = []
    for path in _bundle_files():
        if path.suffix in {".html", ".js", ".css"}:
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def _section(text: str, heading: str) -> str:
    marker = f"## {heading}"
    match = re.search(rf"^{re.escape(marker)}\s*$", text, re.MULTILINE)
    assert match is not None, f"no {marker} section"
    rest = text[match.end() :]
    end = re.search(r"^## ", rest, re.MULTILINE)
    return rest if end is None else rest[: end.start()]


def _traceability_rows() -> dict[str, str]:
    section = _section(_source(SPEC), "Traceability")
    rows: dict[str, str] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"AC-\d+", cells[0]):
            rows[cells[0]] = cells[2]
    return rows


def _dart_block(source: str, header: str) -> str:
    start = source.index(header)
    brace = source.index("{", start)
    depth = 0
    for index in range(brace, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[brace + 1 : index]
    raise AssertionError(f"unbalanced block for {header!r}")


def _kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


def _css_blocks(source: str) -> tuple[dict[str, str], dict[str, str]]:
    stripped = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    root_match = re.search(r":root\s*\{(?P<body>[^}]*)\}", stripped)
    light_match = re.search(
        r'\[data-theme=["\']light["\']\]\s*\{(?P<body>[^}]*)\}', stripped
    )
    assert root_match is not None, "tokens.css has no :root block"
    assert light_match is not None, 'tokens.css has no [data-theme="light"] block'

    def declarations(body: str) -> dict[str, str]:
        found: dict[str, str] = {}
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body):
            found[name] = value.strip()
        return found

    return declarations(root_match["body"]), declarations(light_match["body"])


def _number(value: str) -> float:
    cleaned = value.strip().lower()
    for suffix in ("px", "ms"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
    return float(cleaned)


def _hex_luminance(value: str) -> float:
    color = value.strip().lstrip("#")
    assert len(color) == 6, f"not an opaque hex colour: {value!r}"
    channels = [int(color[index : index + 2], 16) / 255 for index in (0, 2, 4)]

    def linear(channel: float) -> float:
        if channel <= 0.03928:
            return channel / 12.92
        return math.pow((channel + 0.055) / 1.055, 2.4)

    red, green, blue = (linear(channel) for channel in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground: str, background: str) -> float:
    first = _hex_luminance(foreground)
    second = _hex_luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


# ─── AC-1 / N-8: shell is data-free, legacy pages unchanged ──────────────────


def test_console_shell_is_data_free_and_legacy_pages_unchanged() -> None:
    """GET /console serves the SPA shell and /ui + /admin keep their bytes."""
    from cortex.api.static_console import console_asset_path

    client = _client()
    shell = client.get("/console", headers={"Accept": "text/html"})
    assert shell.status_code == 200, shell.text
    assert shell.headers["content-type"].startswith("text/html")
    assert shell.headers["cache-control"] == "no-cache"
    body = shell.text
    assert body == (BUNDLE / "index.html").read_text(encoding="utf-8")

    # The shell carries no conversation data and no credential.
    for forbidden in (
        "cortex.console.token",
        "Authorization",
        "Bearer ",
        "conversation_id",
        "thread_id",
        "api_keys",
    ):
        assert forbidden not in body, f"shell leaks {forbidden!r}"

    # SPA fallback for the client routes, never for a missing asset.
    for path in (
        "/console/debug",
        "/console/voice",
        "/console/debug/threads/abc",
        "/console/debug/threads/abc?run=def",
    ):
        fallback = client.get(path, headers={"Accept": "text/html"})
        assert fallback.status_code == 200, (path, fallback.text)
        assert fallback.text == body, path

    missing = client.get("/console/assets/missing.js")
    assert missing.status_code == 404, missing.text
    assert missing.text != body

    # Traversal is refused by the safe resolver and over HTTP.
    assert console_asset_path(BUNDLE, "../main.py") is None
    assert console_asset_path(BUNDLE, "assets/../../main.py") is None
    assert console_asset_path(BUNDLE, "/etc/passwd") is None
    assert console_asset_path(BUNDLE, "missing.js") is None
    assert console_asset_path(BUNDLE, "debug") == (BUNDLE / "index.html").resolve()
    traversal = client.get("/console/assets/..%2F..%2Fmain.py")
    assert traversal.status_code == 404, traversal.text

    # Non-GET requests are rejected (405), not served the shell.
    for method in ("post", "put", "patch", "delete"):
        response = getattr(client, method)(
            "/console", headers={"Accept": "text/html"}
        )
        assert response.status_code == 405, (method, response.text)

    # Legacy pages keep their current bytes; /ui still uses sessions.
    ui = client.get("/ui")
    assert ui.status_code == 200, ui.text
    assert ui.content == (STATIC_DIR / "index.html").read_bytes()
    assert "/sessions" in ui.text
    admin = client.get("/admin")
    assert admin.status_code == 200, admin.text
    assert admin.content == (STATIC_DIR / "admin.html").read_bytes()


# ─── AC-1 / N-9: pinned CSP on shell and every asset ─────────────────────────


def test_console_csp_header_is_pinned() -> None:
    """Every shell/asset response carries the exact pinned CSP and no-cache."""
    from cortex.api.static_console import CONSOLE_CSP

    assert CONSOLE_CSP == EXPECTED_CSP
    client = _client()
    files = _bundle_files()
    for file in files:
        relative = file.relative_to(BUNDLE).as_posix()
        url = "/console" if relative == "index.html" else f"/console/{relative}"
        response = client.get(url, headers={"Accept": "text/html"})
        assert response.status_code == 200, (relative, response.text)
        assert response.headers["content-security-policy"] == EXPECTED_CSP, relative
        assert response.headers["cache-control"] == "no-cache", relative
        assert response.content == file.read_bytes(), relative

    fallback = client.get("/console/debug", headers={"Accept": "text/html"})
    assert fallback.status_code == 200
    assert fallback.headers["content-security-policy"] == EXPECTED_CSP


# ─── AC-2 / N-11: token key, bearer header, 401 -> gate, forget token ────────


def test_console_token_key_and_401_handling() -> None:
    """Token storage key, bearer header, 401 surfacing and forget-token semantics."""
    token_source = _source(WEB_SRC / "auth" / "token.ts")
    assert 'TOKEN_KEY = "cortex.console.token"' in token_source
    for function in ("readToken", "writeToken", "clearToken"):
        assert re.search(rf"export function {function}\b", token_source), function
    assert "removeItem(TOKEN_KEY)" in token_source
    assert "localStorage.clear" not in token_source
    assert "cortex.token" not in token_source
    assert "cortex.admin.token" not in token_source
    assert "sessionStorage" not in token_source
    assert "cookie" not in token_source

    client_source = _source(WEB_SRC / "api" / "client.ts")
    assert "Authorization:" in client_source
    assert "`Bearer ${token}`" in client_source
    assert "class UnauthorizedError" in client_source
    assert "status === 401" in client_source
    assert "/conversation" in client_source
    assert "/conversation/pending-consent" in client_source
    assert "404" in client_source
    assert "sessionStorage" not in client_source
    assert "document.cookie" not in client_source

    app_source = _source(WEB_SRC / "App.tsx")
    assert "UnauthorizedError" in app_source
    assert "readToken" in app_source
    # A 401 must not clear loaded turns: no wiping in the catch path.
    conversation_source = _source(WEB_SRC / "views" / "ConversationView.tsx")
    assert "UnauthorizedError" in conversation_source
    assert "setTurns([])" not in conversation_source

    gate_source = _source(WEB_SRC / "views" / "TokenGate.tsx")
    assert "writeToken" in gate_source
    assert "clearToken" in gate_source
    assert "OnConnect" in gate_source or "onConnect" in gate_source

    bundle = _bundle_text()
    assert "cortex.console.token" in bundle
    assert "cortex.console.theme" in bundle
    assert "cortex.admin.token" not in bundle


# ─── AC-3 / N-10: no session list, no session creation, no session_id ────────


def test_console_never_creates_sessions() -> None:
    """The console source and bundle never mention /sessions or session_id."""
    sources = _web_source_texts()
    for relative, text in sources.items():
        for forbidden in ("/sessions", "session_id", "sessionId"):
            assert forbidden not in text, f"{relative} contains {forbidden!r}"

    bundle = _bundle_text()
    for forbidden in ("/sessions", "session_id", "sessionId"):
        assert forbidden not in bundle, f"the bundle contains {forbidden!r}"

    client_source = _source(WEB_SRC / "api" / "client.ts")
    # Only the documented conversation/chat/debug routes are addressed.
    paths = re.findall(r'["\'`](/[^"\'`\s]*)["\'`]', client_source)
    allowed_prefixes = (
        "/conversation",
        "/chat/stream",
        "/debug/threads",
        "/debug/runs",
    )
    for path in paths:
        if path.startswith("/assets") or path == "/":
            continue
        assert path.startswith(allowed_prefixes), f"unexpected API path {path!r}"
    # Never a session-creating request.
    assert '"/sessions' not in client_source
    stream_start = client_source.rindex("streamChat")
    stream_end = client_source.rindex("resumeStream")
    assert 'method: "POST"' in client_source[stream_start:stream_end]
    assert client_source[stream_end:].count('method: "POST"') == 0


# ─── AC-4 / N-13: mirrored tokens, contrast and reduced motion ───────────────


def test_console_tokens_mirror_dart_and_contrast() -> None:
    """CSS tokens equal mobile/lib/design/tokens.dart; text clears 4.5:1."""
    css = _source(TOKENS_CSS)
    root, light = _css_blocks(css)
    dart = _source(TOKENS_DART)

    dark_block = dart.split("static const dark = CortexColors(", 1)[1].split(");", 1)[0]
    light_block = dart.split("static const light = CortexColors(", 1)[1].split(
        ");", 1
    )[0]

    def colors(block: str) -> dict[str, str]:
        return {
            name: value.lower()
            for name, value in re.findall(
                r"(\w+):\s*Color\(0xFF([0-9A-Fa-f]{6})\)", block
            )
        }

    dart_dark = colors(dark_block)
    dart_light = colors(light_block)
    assert set(dart_dark) == set(COLOR_ROLES)
    assert set(dart_light) == set(COLOR_ROLES)
    for role, variable in COLOR_ROLES.items():
        assert variable in root, f"tokens.css :root lacks {variable}"
        assert variable in light, f"tokens.css light lacks {variable}"
        assert root[variable].lower().lstrip("#") == dart_dark[role], variable
        assert light[variable].lower().lstrip("#") == dart_light[role], variable

    # Spacing, radii, sizes, type and motion numeric mirrors.
    space = _dart_block(dart, "abstract final class CortexSpace")
    for name, value in re.findall(
        r"static const double (\w+) = ([0-9.]+);", space
    ):
        variable = f"--space-{_kebab(name)}"
        assert variable in root, f"missing {variable}"
        assert _number(root[variable]) == float(value), variable

    radius = _dart_block(dart, "abstract final class CortexRadius")
    for name, value in re.findall(
        r"static const double (\w+) = ([0-9.]+);", radius
    ):
        variable = f"--radius-{_kebab(name)}"
        assert variable in root, f"missing {variable}"
        assert _number(root[variable]) == float(value), variable

    size = _dart_block(dart, "abstract final class CortexSize")
    for name, value in re.findall(
        r"static const double (\w+) = ([0-9.]+);", size
    ):
        variable = f"--size-{_kebab(name)}"
        assert variable in root, f"missing {variable}"
        assert _number(root[variable]) == float(value), variable

    type_scale = _dart_block(dart, "abstract final class CortexType")
    for name, value in re.findall(
        r"static const double (\w+(?:Size|Height)) = ([0-9.]+);", type_scale
    ):
        variable = f"--type-{_kebab(name)}"
        assert variable in root, f"missing {variable}"
        assert _number(root[variable]) == float(value), variable

    motion = _dart_block(dart, "abstract final class CortexMotion")
    for name, unit, value in re.findall(
        r"static const Duration (\w+) = Duration\((milliseconds|seconds):\s*(\d+)\);",
        motion,
    ):
        variable = f"--motion-{_kebab(name)}"
        expected = float(value) * (1000 if unit == "seconds" else 1)
        assert variable in root, f"missing {variable}"
        assert _number(root[variable]) == expected, variable
    for name, value in re.findall(
        r"static const double (\w+) = ([0-9.]+);", motion
    ):
        variable = f"--motion-{_kebab(name)}"
        assert variable in root, f"missing {variable}"
        assert _number(root[variable]) == float(value), variable
    expected_curves = {
        "standard": "cubic-bezier(0.215, 0.61, 0.355, 1)",
        "entrance": "cubic-bezier(0.34, 1.56, 0.64, 1)",
        "exit": "cubic-bezier(0.32, 0, 0.67, 0)",
        "breath": "cubic-bezier(0.37, 0, 0.63, 1)",
    }
    for curve, expected in expected_curves.items():
        variable = f"--motion-curve-{curve}"
        assert variable in root, curve
        assert root[variable].replace(" ", "") == expected.replace(" ", ""), (
            variable,
            root[variable],
        )

    # Every text role clears 4.5:1 on canvas, surface and raised in both themes.
    for theme_name, theme in (("dark", root), ("light", light)):
        for background in ("--canvas", "--surface", "--raised"):
            for role in ("--text", "--text2", "--muted"):
                ratio = _contrast(theme[role], theme[background])
                assert ratio >= 4.5, (
                    f"{theme_name}: {role} on {background} is {ratio:.2f}:1"
                )
        assert _contrast(theme["--text"], theme["--accent-soft"]) >= 4.5, theme_name
        assert _contrast(theme["--on-accent"], theme["--accent"]) >= 4.5, theme_name

    # prefers-reduced-motion disables animations and transitions.
    assert "@media (prefers-reduced-motion: reduce)" in css
    reduced = css.split("@media (prefers-reduced-motion: reduce)", 1)[1]
    assert "animation: none" in reduced
    assert "transition: none" in reduced


# ─── AC-5 / N-18: disabled voice placeholder, no mic, no network ─────────────


def test_voice_slot_is_disabled_placeholder() -> None:
    """VoiceSlot is a disabled control with the exact accessible label."""
    slot = _source(WEB_SRC / "views" / "VoiceSlot.tsx")
    label = "Voice call — coming with the voice workstream"
    assert label in slot
    assert "disabled" in slot
    assert "onClick" not in slot
    assert "getUserMedia" not in slot
    assert "mediaDevices" not in slot

    placeholder = _source(WEB_SRC / "views" / "VoicePlaceholder.tsx")
    assert "coming" in placeholder.lower()
    assert "microphone" not in placeholder.lower() or "no microphone" in placeholder.lower()
    assert "getUserMedia" not in placeholder

    client_source = _source(WEB_SRC / "api" / "client.ts")
    assert "/voice" not in client_source
    assert "fetchImpl(" in client_source

    for relative, text in _web_source_texts().items():
        for forbidden in (
            "getUserMedia",
            "mediaDevices",
            "RTCPeerConnection",
            "AudioContext",
            "webkitSpeechRecognition",
        ):
            assert forbidden not in text, f"{relative} contains {forbidden!r}"

    # Neither the slot nor the placeholder issues a network request.
    assert "fetch(" not in slot and "fetchImpl(" not in slot
    assert "fetch(" not in placeholder and "fetchImpl(" not in placeholder

    routes_source = _source(WEB_SRC / "lib" / "routes.ts")
    assert "/console/voice" in routes_source
    assert 'name: "voice"' in routes_source
    assert label in _bundle_text()


# ─── AC-6 / N-19: committed bundle matches build manifest and CI web job ─────


def test_console_bundle_matches_build_manifest() -> None:
    """The committed bundle is a self-contained Vite build the script can diff."""
    index = _source(BUNDLE / "index.html")
    assert "<script" in index
    script_tags = re.findall(r"<script\b([^>]*)>", index)
    assert script_tags, "index.html has no script tag"
    for attributes in script_tags:
        assert re.search(r'\bsrc="(/console/assets/[^"]+)"', attributes), attributes
        assert "type=\"module\"" in attributes
    assert "<style" not in index
    assert "style=" not in index
    assert "innerHTML" not in index
    assert not re.search(r"<script[^>]*>[^<]+</script>", index), "inline script found"

    referenced = set(re.findall(r'(?:src|href)="(/console/assets/[^"]+)"', index))
    assert referenced, "index.html references no assets"
    for url in referenced:
        relative = url.removeprefix("/console/")
        asset = BUNDLE / relative
        assert asset.is_file(), f"index.html references missing {relative}"
        assert asset.stat().st_size > 0, relative

    files = {path.relative_to(BUNDLE).as_posix() for path in _bundle_files()}
    expected_files = {"index.html"} | {
        url.removeprefix("/console/") for url in referenced
    }
    assert files == expected_files, f"stray bundle files: {files - expected_files}"
    assert any(name.endswith(".js") for name in files)
    assert any(name.endswith(".css") for name in files)

    # The built CSS carries both ramps and the reduced-motion rule.
    built_css = "\n".join(
        (BUNDLE / name).read_text(encoding="utf-8")
        for name in sorted(files)
        if name.endswith(".css")
    ).lower()
    for color in ("#12100f", "#fbf6f2", "#e0867b", "#b0524c"):
        assert color in built_css, color
    assert "prefers-reduced-motion" in built_css

    # The built JS carries the current slice's user-visible markers.
    built_js = "\n".join(
        (BUNDLE / name).read_text(encoding="utf-8")
        for name in sorted(files)
        if name.endswith(".js")
    )
    for marker in (
        "cortex.console.token",
        "One conversation, always yours",
        "Voice call — coming with the voice workstream",
    ):
        assert marker in built_js, marker

    # The source build artifacts exist and target the committed bundle directory.
    assert (WEB / "index.html").is_file()
    assert (WEB / "vite.config.ts").is_file()
    assert (WEB / "tsconfig.json").is_file()
    vite_config = _source(WEB / "vite.config.ts")
    assert "outDir" in vite_config
    assert "../src/cortex/api/static/console" in vite_config
    assert "emptyOutDir: true" in vite_config
    assert (WEB / "src" / "main.tsx").is_file()

    script = _source(WEB / "scripts" / "check-bundle.mjs")
    assert "mkdtemp" in script
    assert "outDir" in script
    assert "process.exitCode = 1" in script
    assert "readFile" in script
    assert "console" in script and "committedDir" in script


def test_console_ci_runs_web_job() -> None:
    """CI has a Node 22 web job running typecheck, tests, build and bundle diff."""
    workflow = yaml.safe_load(_source(WORKFLOW))
    assert isinstance(workflow, dict)
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict)
    web_job = jobs.get("web")
    assert isinstance(web_job, dict), "ci.yml has no `web` job"
    defaults = web_job.get("defaults", {})
    working_directory = (
        defaults.get("run", {}).get("working-directory")
        if isinstance(defaults, dict)
        else None
    )
    steps = [step for step in web_job.get("steps", []) if isinstance(step, dict)]
    step_dirs = {step.get("working-directory") for step in steps if step.get("working-directory")}
    assert working_directory == "web" or step_dirs == {"web"}, (
        "the web job must run in web/"
    )
    assert any(
        str(step.get("uses", "")).startswith("actions/setup-node@")
        and str(step.get("with", {}).get("node-version", "")) == "22"
        for step in steps
    ), "the web job must set up Node 22"
    commands = "\n".join(str(step.get("run", "")) for step in steps)
    for command in (
        "npm ci",
        "npm run typecheck",
        "npm test",
        "npm run build",
        "node scripts/check-bundle.mjs",
    ):
        assert command in commands, f"the web job does not run `{command}`"
    assert "secrets." not in yaml.safe_dump(web_job)

    import json

    package = json.loads(_source(WEB / "package.json"))
    for script in ("dev", "build", "typecheck", "test", "check:bundle"):
        assert script in package.get("scripts", {}), f"package.json lacks {script}"
    assert (WEB / "package-lock.json").is_file()


# ─── N-14: untrusted content is text, never innerHTML ────────────────────────


def test_console_renders_untrusted_content_as_text() -> None:
    """No untrusted HTML sink exists in the console source."""
    for relative, text in _web_source_texts().items():
        for forbidden in (
            "dangerouslySetInnerHTML",
            ".innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
        ):
            assert forbidden not in text, f"{relative} uses {forbidden!r}"

    conversation = _source(WEB_SRC / "views" / "ConversationView.tsx")
    assert "{message.content}" in conversation
    debug = _source(WEB_SRC / "views" / "DebugThreadDetail.tsx")
    assert "{message.content}" in debug
    payload_viewer = _source(WEB_SRC / "views" / "PayloadViewer.tsx")
    assert "JSON.stringify" in payload_viewer
    assert "navigator.clipboard" in payload_viewer
    assert "<pre" in payload_viewer
    # Markdown output is parsed to data and rendered as React text nodes.
    markdown = _source(WEB_SRC / "lib" / "markdown.ts")
    assert "innerHTML" not in markdown
    assert "createElement" not in markdown
    # Link targets are limited to http, https and mailto; everything else is text.
    assert "export function safeLinkTarget" in markdown
    safe_start = markdown.index("export function safeLinkTarget")
    safe_end = markdown.index("function findClosingParen", safe_start)
    safe_link = markdown[safe_start:safe_end]
    for scheme in ('"http:"', '"https:"', '"mailto:"'):
        assert scheme in safe_link, scheme
    for forbidden_scheme in ("javascript", "data:", "file:", "ftp:"):
        assert forbidden_scheme not in safe_link, forbidden_scheme
    renderer = _source(WEB_SRC / "views" / "MarkdownText.tsx")
    assert "parseMarkdown(" in renderer
    assert "parseInline(" in renderer
    assert "navigator.clipboard" in renderer
    assert "node.text" in renderer
    assert "node.label" in renderer
    assert "Copy code" in renderer
    assert "href={node.href}" in renderer
    # The renderer emits React elements/text only; no raw HTML sink exists.
    assert "dangerouslySetInnerHTML" not in renderer
    assert "innerHTML" not in renderer


# ─── N-15: resume uses turn_id + after, never re-POST ────────────────────────


def test_console_resume_uses_turn_id_and_after() -> None:
    """Reconnect reads GET /chat/stream/resume with turn_id + after and filters."""
    client_source = _source(WEB_SRC / "api" / "client.ts")
    start = client_source.rindex("resumeStream")
    end = client_source.rindex("listThreads")
    resume = client_source[start:end]
    assert "/chat/stream/resume" in resume
    assert "turn_id" in resume
    assert "after" in resume
    assert "frame.id <= after" in resume
    assert "POST" not in resume
    assert "session" not in resume

    stream_start = client_source.rindex("streamChat")
    stream = client_source[stream_start:start]
    assert '"/chat/stream"' in stream
    assert 'method: "POST"' in stream
    assert "JSON.stringify({ message })" in stream

    # The conversation reconnect path calls resumeStream with the turn cursor
    # and never re-POSTs (streamChat) from the reconnect handler.
    view = _source(WEB_SRC / "views" / "ConversationView.tsx")
    assert "client.resumeStream(" in view
    assert "resumeCursor" in view
    assert "cursor.turnId" in view
    assert "cursor.after" in view
    assert "frame.id <= cursor.after" in view
    assert "Reconnect" in view
    reconnect_start = view.index("const handleReconnect")
    reconnect_end = view.index("const retryTurn", reconnect_start)
    reconnect = view[reconnect_start:reconnect_end]
    assert "resumeStream" in reconnect
    assert "streamChat" not in reconnect

    bundle = _bundle_text()
    assert "/chat/stream/resume" in bundle
    assert "turn_id" in bundle


# ─── N-12: consent labels mirror access.py, never auto-approved ──────────────


def test_console_consent_labels_mirror_access_py() -> None:
    """The console mirrors CONSENT_OPTIONS/CONSENT_LABELS exactly, in order, and freezes."""
    access = _source(ROOT / "src" / "cortex" / "shared" / "access.py")
    access_match = re.search(
        r"CONSENT_OPTIONS:\s*tuple\[str,\s*\.\.\.\]\s*=\s*\((?P<body>[^)]*)\)",
        access,
        re.DOTALL,
    )
    assert access_match is not None, "access.py has no CONSENT_OPTIONS tuple"
    access_labels = re.findall(r'"([^"]+)"', access_match["body"])
    assert access_labels == ["approve", "approve for this session", "deny"]
    assert access_labels == list(CONSENT_OPTIONS)

    consent = _source(WEB_SRC / "lib" / "consent.ts")
    match = re.search(r"CONSENT_OPTIONS\s*=\s*\[(?P<body>[^\]]*)\]", consent)
    assert match is not None, "web/src/lib/consent.ts has no CONSENT_OPTIONS array"
    labels = re.findall(r'"([^"]+)"', match["body"])
    assert labels == access_labels

    labels_match = re.search(
        r"export const CONSENT_LABELS\s*=\s*(?:CONSENT_OPTIONS|\[(?P<body>[^\]]*)\])",
        consent,
    )
    assert labels_match is not None, "consent.ts has no CONSENT_LABELS export"
    if labels_match["body"] is not None:
        assert re.findall(r'"([^"]+)"', labels_match["body"]) == access_labels

    # No label outside the Python tuple appears in shipped source.
    all_source = "\n".join(_web_source_texts().values())
    for label in re.findall(r'"(approve[^"]*|deny)"', all_source):
        assert label in CONSENT_OPTIONS, f"invented consent label {label!r}"
    for label in labels:
        assert label in all_source

    card = _source(WEB_SRC / "views" / "ConsentCard.tsx")
    assert "CONSENT_OPTIONS" in card
    assert ".map(" in card
    assert "onAnswer(label)" in card or "onAnswer(option)" in card
    assert "useEffect" not in card, "consent must never be sent automatically"
    assert "disabled" in card
    assert "onClick" in card

    turn = _source(WEB_SRC / "state" / "turn.ts")
    assert "export function answerConsent" in turn
    assert "CONSENT_LABELS" in turn
    assert ".includes(label)" in turn
    assert "answeredLabel === null" in turn
    assert "export function answerAskUser" in turn

    # The two slice-1 contract witness labels are still present verbatim.
    assert "approve" in CONSENT_OPTIONS
    assert "approve for this session" in CONSENT_OPTIONS
    assert "deny" in CONSENT_OPTIONS


# ─── N-16: debug panel is read-only (GET only) ───────────────────────────────


def test_debug_panel_is_get_only() -> None:
    """Debug reads are GET-only, the panel is read-only and the server routes stay GET."""
    client_source = _source(WEB_SRC / "api" / "client.ts")
    debug_start = client_source.rindex("listThreads")
    debug = client_source[debug_start:]
    for endpoint in (
        "/debug/threads",
        "/debug/threads/",
        "/debug/runs/",
        "/events",
    ):
        assert endpoint in debug, endpoint
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert method not in debug, f"debug endpoint uses {method}"
    for method_name in ("listThreads", "getThread", "getRun", "listRunEvents"):
        assert re.search(rf"\b{method_name}\b", debug), method_name
    # Each of the four debug clients explicitly uses GET.
    assert debug.count('method: "GET"') >= 4, (
        "every debug client method must explicitly use GET"
    )
    assert "NotFoundError" in client_source
    assert "UnauthorizedError" in client_source

    debug_view_names = (
        "DebugPanel.tsx",
        "DebugThreadsList.tsx",
        "DebugThreadDetail.tsx",
        "DebugRunDetail.tsx",
        "EventTimeline.tsx",
        "PayloadViewer.tsx",
    )
    panels = {
        name: _source(WEB_SRC / "views" / name) for name in debug_view_names
    }
    combined = "\n".join(panels.values())
    assert "fetch(" not in combined and "fetchImpl(" not in combined
    for call in ("listThreads", "getThread", "getRun", "listRunEvents"):
        assert call in combined, f"the debug views never call {call}"
    # Retention notice and terminal-status / visibility-gated tail stop are present.
    assert "7 days" in combined
    assert "30 days" in combined
    run_detail = panels["DebugRunDetail.tsx"]
    assert 'run.status !== "running"' in run_detail
    assert "visibilityState" in run_detail
    assert "run_finished" in run_detail
    for terminal in ("completed", "failed", "cancelled"):
        assert terminal in run_detail, terminal
    # No replay/edit/delete/re-run control exists anywhere in the debug source.
    for forbidden in (
        "Replay",
        "Re-run",
        "Rerun",
        "Delete",
        "Edit",
        "onDelete",
        "onEdit",
        "onReplay",
        "onRerun",
    ):
        assert forbidden not in combined, f"debug panel exposes {forbidden!r}"
    for forbidden_path in ("/debug/input", "/conversation/delete"):
        assert forbidden_path not in combined

    # The server /debug surface is unchanged: four GET routes, zero mutating methods.
    debug_routes = _source(ROOT / "src" / "cortex" / "api" / "routes" / "debug.py")
    assert len(re.findall(r"@router\.get\(", debug_routes)) == 4
    assert not re.search(
        r"@router\.(?:post|put|patch|delete)\(", debug_routes
    ), "the debug server routes must stay read-only GET"
    for path in (
        '"/threads"',
        '"/threads/{thread_id}"',
        '"/runs/{run_id}"',
        '"/runs/{run_id}/events"',
    ):
        assert path in debug_routes, path

    # Every network call in the client source is a GET except streamChat's POST.
    all_sources = _web_source_texts()
    for relative, text in all_sources.items():
        if relative.endswith("api/client.ts"):
            continue
        assert "fetch(" not in text and "fetchImpl(" not in text, (
            f"{relative} fetches directly"
        )


# ─── N-17: no policy in the client (ADR-0032) ────────────────────────────────


def test_console_contains_no_policy() -> None:
    """The client never decides permissions, routing or approvals."""
    forbidden_identifiers = (
        "evaluatePolicy",
        "checkPermission",
        "canUseTool",
        "allowTool",
        "autoApprove",
        "autoApproveConsent",
        "decideRoute",
        "routeThread",
        "selectThread",
        "isToolAllowed",
        "permissionDecision",
    )
    for relative, text in _web_source_texts().items():
        lowered = text.lower()
        assert "permission" not in lowered, f"{relative} mentions permission"
        assert "policy" not in lowered, f"{relative} mentions policy"
        for identifier in forbidden_identifiers:
            assert identifier not in text, f"{relative} contains {identifier!r}"
    consent = _source(WEB_SRC / "lib" / "consent.ts")
    assert "if " not in consent
    # The client sends the message it is given; it never rewrites a label.
    client_source = _source(WEB_SRC / "api" / "client.ts")
    assert "JSON.stringify({ message })" in client_source
    assert "CONSENT_OPTIONS" not in client_source
    # Cards only answer on an explicit user click; retry is never automatic.
    for view_name in ("ConsentCard.tsx", "AskUserCard.tsx", "ErrorPart.tsx"):
        view = _source(WEB_SRC / "views" / view_name)
        assert "useEffect" not in view, f"{view_name} must not act on mount"
        assert "streamChat" not in view, f"{view_name} must not send on its own"
    error_view = _source(WEB_SRC / "views" / "ErrorPart.tsx")
    assert "onClick={onRetry}" in error_view
    assert "Retry" in error_view


# ─── N-3 / N-20: no migration, existing wire contracts unchanged ─────────────


def test_no_migration_and_wire_contracts_unchanged() -> None:
    """No migration is added and the consumed API shapes are unchanged."""
    migration_names = {path.name for path in MIGRATIONS.glob("*.sql")}
    assert migration_names == EXPECTED_MIGRATIONS, (
        f"migrations changed: {migration_names ^ EXPECTED_MIGRATIONS}"
    )

    settings = MagicMock()
    settings.version = "0.1.0"
    app = create_api_app(settings)
    schema: dict[str, Any] = app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    conversation_get = paths["/conversation"]["get"]
    ref = conversation_get["responses"]["200"]["content"]["application/json"]["schema"][
        "$ref"
    ]
    conversation_schema = components[ref.rsplit("/", 1)[-1]]
    assert set(conversation_schema["properties"]) == {
        "conversation",
        "turns",
        "next_before",
    }

    consent_schema = components["ConversationPendingConsent"]
    assert set(consent_schema["properties"]) == {
        "conversation_id",
        "thread_id",
        "session_id",
        "run_id",
        "tool_name",
        "tool_call_id",
        "question",
        "options",
    }
    assert "session_id" in components["ChatRequest"]["properties"]
    assert set(components["ConversationTurnResponse"]["properties"]) == {
        "thread_id",
        "run_id",
        "thread_kind",
        "started_at",
        "messages",
    }

    resume_params = {
        parameter["name"]
        for parameter in paths["/chat/stream/resume"]["get"].get("parameters", [])
    }
    assert {"turn_id", "after"} <= resume_params

    for path in (
        "/debug/threads",
        "/debug/threads/{thread_id}",
        "/debug/runs/{run_id}",
        "/debug/runs/{run_id}/events",
    ):
        methods = {
            method.lower()
            for method in paths[path]
            if method.lower() in {"get", "post", "put", "patch", "delete"}
        }
        assert methods == {"get"}, (path, methods)

    # No schema for a console/session-list route was introduced.
    for path in paths:
        assert "sessions" not in path or path.startswith("/sessions"), path


# ─── N-1: no new cortex module, no Python import of web/ ─────────────────────


def test_web_console_adds_no_cortex_module_or_python_import() -> None:
    """web/ stays a client package; no new cortex package or Python edge."""
    cortex_root = ROOT / "src" / "cortex"
    packages = {
        path.name
        for path in cortex_root.iterdir()
        if path.is_dir() and path.name != "__pycache__"
    }
    assert packages == EXPECTED_CORTEX_PACKAGES, (
        f"unexpected cortex packages: {packages ^ EXPECTED_CORTEX_PACKAGES}"
    )
    top_level = {path.name for path in cortex_root.glob("*.py")}
    assert top_level == {"__init__.py", "__main__.py", "cli.py", "main.py"}
    assert (cortex_root / "api" / "static_console.py").is_file()

    # No Python package/source under web/.
    assert not (WEB / "__init__.py").exists()
    assert not (WEB / "pyproject.toml").exists()
    assert list((WEB / "src").rglob("*.py")) == []
    assert list((WEB / "scripts").rglob("*.py")) == []

    # No Python file imports web/.
    for path in sorted((ROOT / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.split(".")[0] == "web", path
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.split(".")[0] == "web", path
                assert not node.module.startswith("web."), path


# ─── N-5: HTTP only, no event bus addition ───────────────────────────────────


def test_console_consumes_http_only_and_adds_no_bus_event() -> None:
    """The server helper adds no bus event and the client speaks HTTP only."""
    helper_path = ROOT / "src" / "cortex" / "api" / "static_console.py"
    helper = _source(helper_path)
    tree = ast.parse(helper)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("cortex"), alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("cortex"), node.module
    for forbidden in ("publish", "subscribe", "EventBus", "event_bus"):
        assert forbidden not in helper, forbidden

    main_source = _source(ROOT / "src" / "cortex" / "api" / "main.py")
    assert "mount_console" in main_source
    assert "publish" not in main_source
    assert "subscribe" not in main_source

    sources = _web_source_texts()
    fetch_owners = [
        relative
        for relative, text in sources.items()
        if "fetch(" in text or "fetchImpl(" in text
    ]
    assert fetch_owners == ["web/src/api/client.ts"], fetch_owners
    for relative, text in sources.items():
        for forbidden in (
            "EventSource",
            "WebSocket",
            "XMLHttpRequest",
            "sendBeacon",
            "axios",
        ):
            assert forbidden not in text, f"{relative} uses {forbidden!r}"

    client_source = _source(WEB_SRC / "api" / "client.ts")
    for forbidden in ("/goals", "/minions", "/admin", "/notifications"):
        assert forbidden not in client_source, forbidden


# ─── Traceability: every named web test exists ───────────────────────────────


@pytest.mark.parametrize("ac_id", [f"AC-{number}" for number in range(1, 28)])
def test_the_acceptance_criterion_names_a_web_test_that_exists(ac_id: str) -> None:
    """Every Vitest test named in the Traceability web-test column exists."""
    rows = _traceability_rows()
    assert len(rows) == 27, f"expected 27 Traceability rows, found {len(rows)}"
    assert set(rows) == {f"AC-{number}" for number in range(1, 28)}, (
        f"Traceability rows differ from AC-1..AC-27: {sorted(rows)}"
    )
    assert ac_id in rows, f"the Traceability table has no row for {ac_id}"
    cell = rows[ac_id].strip()
    if cell in ("-", "—"):
        assert ac_id == "AC-27", f"{ac_id}: only AC-27 has no web test"
        return
    entries: list[tuple[str, str]] = []
    for part in cell.split(";"):
        match = WEB_TEST_ENTRY.fullmatch(part.strip())
        assert match is not None, f"{ac_id}: cannot parse web test entry {part.strip()!r}"
        entries.append((match["path"], match["name"]))
    assert entries, f"{ac_id}: names no web test"
    for relative, name in entries:
        path = ROOT / relative
        assert path.is_file(), f"{ac_id}: {relative} does not exist"
        names = set(WEB_TEST_CALL.findall(path.read_text(encoding="utf-8")))
        flat = {entry[1] for entry in names}
        assert name in flat, f"{ac_id}: {relative} has no test named {name!r}"


def test_console_debug_thread_pagination_uses_oldest_message_fallback() -> None:
    """Shipping debug API returns no next_before on thread detail; a full page must page by oldest."""
    source = (ROOT / "web/src/views/DebugThreadDetail.tsx").read_text(encoding="utf-8")
    assert "detail.messages.length >= 50" in source
    assert "oldestMessageAt" in source
    assert "before" in source and "getThread" in source
