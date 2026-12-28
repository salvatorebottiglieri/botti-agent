"""Cross-language contract tests bridging the Dart notification suite into Python.

Issue #249 / #260-#262. The traceability guard resolves Python test nodeids only,
so the Dart witnesses that pin the mobile behaviour are pinned here as text
assertions over the app's source and test suite: a wire name, key template,
consent label, manifest declaration or witness title drifting fails these tests.
No Flutter import is involved.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from cortex.notifications import NotificationKind, notification_for_event
from cortex.shared.access import CONSENT_OPTIONS

ROOT = Path(__file__).parents[2]
MOBILE = ROOT / "mobile"
PAYLOAD_DART = MOBILE / "lib" / "src" / "notifications" / "payload.dart"
CONSENT_DART = MOBILE / "lib" / "src" / "api" / "consent.dart"
PLATFORM_NOTIFICATIONS_DART = MOBILE / "lib" / "src" / "platform" / "notifications.dart"
NOTIFICATION_CENTER_DART = MOBILE / "lib" / "src" / "state" / "notification_center.dart"
PARTS_DART = MOBILE / "lib" / "src" / "ui" / "chat" / "parts.dart"
NOTIFICATIONS_TEST_DART = MOBILE / "test" / "notifications_test.dart"
PAYLOAD_TEST_DART = MOBILE / "test" / "notifications_payload_test.dart"
MANIFEST_XML = MOBILE / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
PUBSPEC_YAML = MOBILE / "pubspec.yaml"
BUILD_GRADLE_KTS = MOBILE / "android" / "app" / "build.gradle.kts"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(ROOT)}"
    return path.read_text(encoding="utf-8")


def _assert_titles_present(path: Path, titles: tuple[str, ...]) -> None:
    source = _read(path)
    for title in titles:
        assert title in source, f"{path.name} is missing the witness {title!r}"


def test_dart_wire_kind_constants_equal_python_source() -> None:
    """N-11: the Dart wire kinds are the Python `NotificationKind` values."""
    source = _read(PAYLOAD_DART)
    goal = re.search(r"const String goalTerminalKind = '([^']*)'", source)
    consent = re.search(r"const String consentPendingKind = '([^']*)'", source)

    assert goal is not None, "payload.dart declares no goalTerminalKind constant"
    assert consent is not None, "payload.dart declares no consentPendingKind constant"
    assert goal.group(1) == NotificationKind.GOAL_TERMINAL.value
    assert consent.group(1) == NotificationKind.CONSENT_PENDING.value


def test_dart_payload_key_templates_match_python_keys() -> None:
    """N-4: the Python keys fit the Dart templates and the id derives from the key."""
    goal = notification_for_event(
        "goal.completed",
        {
            "goal_id": "goal-1",
            "description": "Ship the feature",
            "message": "All done",
            "iterations": 3,
            "timestamp": 1234.5,
        },
    )
    consent = notification_for_event(
        "consent.requested",
        {
            "session_id": "session-1",
            "tool_name": "shell",
            "tool_call_id": "call-1",
            "question": "Approve shell? rm -rf /tmp/x",
        },
    )

    assert goal is not None
    assert consent is not None
    assert goal.key == "goal:goal-1:completed"
    assert consent.key == "consent:session-1:call-1"

    source = _read(PAYLOAD_DART)
    assert "'goal:$goalId:$status'" in source
    assert "'consent:$sessionId:$toolCallId'" in source
    assert "int notificationIdFor(String key)" in source


def test_dart_consent_options_equal_python_source() -> None:
    """N-2: the app sends the server's consent labels in the same order."""
    source = _read(CONSENT_DART)
    match = re.search(
        r"const List<String> consentOptions = <String>\[(.*?)\];", source, re.DOTALL
    )

    assert match is not None, "consent.dart declares no consentOptions list"
    dart_options = re.findall(r"'([^']*)'", match.group(1))
    assert dart_options == list(CONSENT_OPTIONS)


def test_dart_consent_flow_has_no_notification_actions() -> None:
    """N-1: no consent answer path lives in the notification files."""
    notification_sources = {
        "notifications/payload.dart": _read(PAYLOAD_DART),
        "platform/notifications.dart": _read(PLATFORM_NOTIFICATIONS_DART),
        "state/notification_center.dart": _read(NOTIFICATION_CENTER_DART),
    }
    forbidden_literals = ("'approve'", "'deny'", "'approve for this session'")
    forbidden_markers = ("ConsentCard", "resolveConsent", "sendAnswer")

    for name, source in notification_sources.items():
        for literal in forbidden_literals:
            assert literal not in source, f"{name} carries a consent answer literal {literal}"
        for marker in forbidden_markers:
            assert marker not in source, f"{name} carries the consent card answer path {marker}"

    assert (
        "answer/option/action fields sent along are ignored, never rendered"
        in _read(PAYLOAD_TEST_DART)
    )


def test_mobile_manifest_and_pubspec_declare_notifications() -> None:
    """#260/#261 dependencies and the Android 13 permission, with no Google services."""
    manifest = _read(MANIFEST_XML)
    assert "android.permission.POST_NOTIFICATIONS" in manifest

    pubspec = _read(PUBSPEC_YAML)
    assert "flutter_local_notifications:" in pubspec
    assert "unifiedpush:" in pubspec

    gradle = _read(BUILD_GRADLE_KTS)
    for name, text in (("pubspec.yaml", pubspec), ("build.gradle.kts", gradle)):
        lowered = text.lower()
        assert "firebase" not in lowered, f"{name} mentions firebase"
        assert "google-services" not in lowered, f"{name} mentions google-services"


def test_mobile_suite_pins_local_notification_witnesses() -> None:
    """N-4/N-9: the local-notification witnesses are pinned in the Dart suite."""
    _assert_titles_present(
        NOTIFICATIONS_TEST_DART,
        (
            "a backgrounded turn entering complete raises exactly one notification",
            "a backgrounded turn failing raises one notification with the error",
            "a backgrounded consent halt raises one notification with the question",
            "resumed suppresses local notifications: the screen is the notification",
            "a polled goal reaching terminal raises one notification only while backgrounded",
            "the terminal notification fires only on the non-terminal -> terminal transition",
            "reopening an already-terminal goal never notifies, even when backgrounded",
            "a goal polled to terminal while resumed does not notify",
            "the same key twice shows one notification",
            "a goal notification tap opens GoalDetailScreen by id, every time",
        ),
    )


def test_mobile_suite_pins_permission_and_status_witnesses() -> None:
    """#260: the rationale, OS permission and Status witnesses are pinned."""
    _assert_titles_present(
        NOTIFICATIONS_TEST_DART,
        (
            "the rationale is never shown while unpaired",
            "after pairing the rationale explains notifications and Not now is remembered",
            "Not now saves the answer and the rationale never shows again",
            "Turn on notifications asks the OS for permission and saves the answer",
            "denied permission shows in Status and the app still works",
            "shows the permission state, the push subscription and the footer truth",
            "shows not registered when there is no subscription",
        ),
    )


def test_mobile_suite_pins_push_subscription_and_payload_witnesses() -> None:
    """#261: the UnifiedPush registration, decoder and key witnesses are pinned."""
    _assert_titles_present(
        NOTIFICATIONS_TEST_DART,
        (
            "the endpoint is registered and its id stored; failures degrade to unregistered",
            "a failed registration never throws and records not registered",
            "a rotated endpoint re-registers and replaces the stored id",
            "unregister removes the stored subscription, clears it and stops the registrar",
            "a failed removal still clears the store and never throws",
            "pairing registers this device endpoint and stores the returned id",
            "a rotated endpoint re-registers and keeps one row per endpoint",
            "Unpair removes the subscription and clears the stored id",
            "a failed removal never blocks unpair",
            "a push message is rendered from facts, never from server text",
            "unknown or malformed push payloads are ignored",
            "push and local for the same key produce one notification",
            "a cold-start launch target opens the goal detail once",
        ),
    )
    _assert_titles_present(
        PAYLOAD_TEST_DART,
        (
            "a goal_terminal payload decodes to its exact facts",
            "a consent_pending payload decodes to its exact facts",
            "unknown kind is ignored",
            "missing required ids yield null, never a throw",
            "the same key always maps to the same 31-bit id",
            "keys that differ by one character map to different ids",
            "the app kinds equal NotificationKind in models.py",
            "the wire key sets pinned on both sides",
        ),
    )


def test_mobile_suite_pins_consent_notification_and_card_witnesses() -> None:
    """#262: the reopened-card, 404/error fallback and no-action witnesses are pinned."""
    _assert_titles_present(
        NOTIFICATIONS_TEST_DART,
        (
            "a consent tap opens Chat, shows the loading card then the frozen card, "
            "and sends the label verbatim",
            "a 404 pending-consent read leaves the stored question as text and no card",
            "a failed pending-consent read leaves no card and the composer active",
        ),
    )
    # The consent copy and no-action witnesses live on the payload suite.
    _assert_titles_present(
        PAYLOAD_TEST_DART,
        (
            "a consent request says what waits, or a sentence when the question is empty",
            "answer/option/action fields sent along are ignored, never rendered",
        ),
    )


def test_notifications_tests_enter_through_the_published_interface() -> None:
    """N-19: notification tests use the door, never private modules or internals."""
    tests_dir = ROOT / "tests"
    scanner = Path(__file__).resolve()
    private_module_paths = (
        "cortex.notifications.repository.",
        "cortex.notifications.publisher.",
    )
    violations: list[str] = []
    for path in sorted(tests_dir.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        # A string-path mock such as patch("cortex.notifications.repository.X") evades
        # the import AST, so scan the raw text too; the scanner itself names the paths.
        if path.resolve() != scanner:
            for needle in private_module_paths:
                if needle in source:
                    violations.append(f"{relative} references private module path {needle!r}")
        tree = ast.parse(source, filename=str(path))
        imports_notifications = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name
                    if name.startswith("cortex.notifications"):
                        imports_notifications = True
                    if name.startswith(
                        ("cortex.notifications.repository", "cortex.notifications.publisher")
                    ):
                        violations.append(f"{relative} imports {name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module.startswith("cortex.notifications"):
                    imports_notifications = True
                if module.startswith(
                    ("cortex.notifications.repository", "cortex.notifications.publisher")
                ):
                    violations.append(f"{relative} imports from {module}")
                elif module == "cortex.notifications":
                    for alias in node.names:
                        if alias.name in {"repository", "publisher"}:
                            violations.append(f"{relative} imports {alias.name} from the door")
        if imports_notifications:
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in {"_client", "_repository"}:
                    violations.append(f"{relative} accesses .{node.attr} on a notification object")

    assert violations == []


def test_dart_notification_center_suppresses_while_resumed() -> None:
    """N-9: the one show path suppresses notifications while the app is resumed."""
    source = _read(NOTIFICATION_CENTER_DART)
    match = re.search(r"void _notify\(AppNotification notification\)\s*\{", source)
    assert match is not None, "notification_center.dart declares no _notify method"

    depth = 1
    index = match.end()
    while index < len(source) and depth > 0:
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
        index += 1
    assert depth == 0, "_notify method braces are unbalanced"

    body = source[match.end() : index - 1]
    assert "if (_presence.resumed) return;" in body

    _assert_titles_present(
        NOTIFICATIONS_TEST_DART,
        (
            "resumed suppresses local notifications: the screen is the notification",
            "a polled goal reaching terminal raises one notification only while backgrounded",
        ),
    )


def test_notifications_module_imports_only_events_and_db() -> None:
    """N-16/N-17: the notifications module imports only itself, events and db."""
    notifications_root = ROOT / "src" / "cortex" / "notifications"
    imported_modules: set[str] = set()
    for path in sorted(notifications_root.glob("*.py")):
        tree = ast.parse(_read(path), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "cortex":
                        imported_modules.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module.split(".")[0] == "cortex":
                    imported_modules.add(module)

    second_components = {
        module.split(".")[1] if "." in module else module for module in imported_modules
    }
    allowed = {"notifications", "events", "db"}
    assert second_components <= allowed, (
        "cortex.notifications imports outside its allowed neighbours: "
        f"{sorted(second_components - allowed)}"
    )


def test_no_container_module_imports_notifications_internals() -> None:
    """N-14: only main and cli may reach past the notifications module door."""
    container_root = ROOT / "src" / "cortex"
    excluded = {"src/cortex/main.py", "src/cortex/cli.py"}
    private_prefixes = (
        "cortex.notifications.repository",
        "cortex.notifications.publisher",
    )
    violations: list[str] = []
    for path in sorted(container_root.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative.startswith("src/cortex/notifications/") or relative in excluded:
            continue
        tree = ast.parse(_read(path), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(private_prefixes):
                        violations.append(f"{relative} imports {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module.startswith(private_prefixes):
                    violations.append(f"{relative} imports from {module}")
                elif module == "cortex.notifications":
                    for alias in node.names:
                        if alias.name in {"repository", "publisher"}:
                            violations.append(
                                f"{relative} imports {alias.name} from the notifications door"
                            )

    assert violations == []


def test_dart_consent_options_rendered_from_part() -> None:
    """N-2: the consent card renders the part's options, constant only as fallback."""
    source = _read(PARTS_DART)
    assert (
        "for (final option in part.options.isEmpty ? consentOptions : part.options)" in source
    ), "parts.dart does not render the consent card options from the part"
    assert "for (final option in consentOptions)" not in source

    _assert_titles_present(
        NOTIFICATIONS_TEST_DART,
        (
            "a consent tap opens Chat, shows the loading card then the frozen card, "
            "and sends the label verbatim",
        ),
    )
