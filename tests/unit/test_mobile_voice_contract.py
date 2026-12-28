"""The mobile voice contract, pinned from the Android, Dart and CI files.

The Android side has no instrumentation test in this environment, so its half
of the contract is read here: the manifest permissions and package-visibility
queries (AC-3, AC-10), the microphone permission requested only from the
dictation start path (AC-3), the channel names, methods, keys, event types,
failure reasons and signatures that Kotlin and Dart must share (AC-9), the
unchanged dependency set and server tree (AC-10), the mobile CI gate (AC-9) and
the Dart tests the spec's traceability table names for each criterion.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MOBILE = ROOT / "mobile"
ANDROID_MAIN = MOBILE / "android" / "app" / "src" / "main"
KOTLIN_DIR = ANDROID_MAIN / "kotlin" / "com" / "cortex" / "cortex_mobile"
MANIFEST = ANDROID_MAIN / "AndroidManifest.xml"
VOICE_BRIDGE = KOTLIN_DIR / "VoiceBridge.kt"
MAIN_ACTIVITY = KOTLIN_DIR / "MainActivity.kt"
VOICE_DART = MOBILE / "lib" / "src" / "platform" / "voice.dart"
PUBSPEC = MOBILE / "pubspec.yaml"
BUILD_GRADLE = MOBILE / "android" / "app" / "build.gradle.kts"
SPEC = ROOT / "docs" / "specs" / "mobile-voice.md"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SERVER_SRC = ROOT / "src" / "cortex"
ANDROID = "{http://schemas.android.com/apk/res/android}"

ALLOWED_PERMISSIONS = {
    "android.permission.INTERNET",
    "android.permission.RECORD_AUDIO",
    "android.permission.POST_NOTIFICATIONS",
}
VOICE_QUERY_ACTIONS = (
    "android.intent.action.PROCESS_TEXT",
    "android.speech.RecognitionService",
    "android.intent.action.TTS_SERVICE",
)
CHANNEL_NAMES = (
    "cortex/voice/recognizer",
    "cortex/voice/recognizer/events",
    "cortex/voice/speaker",
    "cortex/voice/speaker/events",
)
CHANNEL_METHODS = ("start", "stop", "cancel", "speak")
CHANNEL_KEYS = ("language", "text")
EVENT_TYPES = ("partial", "final", "done", "failed")
FAILURE_REASONS = (
    "noRecognizer",
    "permissionDenied",
    "localeUnsupported",
    "noMatch",
    "recognizerError",
    "noEngine",
    "engineInitFailed",
)
DESIGN_SIGNATURES = (
    "class VoiceBridge(",
    "private val activity: Activity",
    "private val messenger: BinaryMessenger",
    "fun register()",
    "fun dispose()",
    "private fun startDictation(languageTag: String, result: MethodChannel.Result)",
    "private fun stopDictation(result: MethodChannel.Result)",
    "private fun cancelDictation(result: MethodChannel.Result)",
    "private fun speak(text: String, languageTag: String, "
    "result: MethodChannel.Result)",
    "private fun stopSpeaking(result: MethodChannel.Result)",
)
# Voice added no package; mobile-notifications (#249) added the two push plugins.
EXPECTED_DEPENDENCIES = {
    "http",
    "flutter_riverpod",
    "flutter_secure_storage",
    "shared_preferences",
    "url_launcher",
    "flutter_local_notifications",
    "unifiedpush",
}
EXPECTED_DEV_DEPENDENCIES = {"flutter_lints"}
SERVER_VOICE_WORD = re.compile(r"\b(?:speech|tts|voice|text_to_speech)\b", re.IGNORECASE)

MOBILE_TEST_ENTRY = re.compile(
    r'`(?P<path>mobile/test/[^`]+\.dart)`\s+—\s+"(?P<name>[^"]+)"'
)
DART_TEST_CALL = re.compile(
    r"""(?<![\w$])(?:test|testWidgets)\s*\(\s*"""
    r'''(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')''',
    re.DOTALL,
)
NO_MOBILE_TEST = {"-", "—"}


def _read(path: Path) -> str:
    assert path.is_file(), f"{path} does not exist"
    return path.read_text(encoding="utf-8")


def _brace_block(source: str, opening: int) -> str:
    depth = 0
    for index in range(opening, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1 : index]
    raise AssertionError("unbalanced braces in source")


def _kotlin_function(source: str, name: str) -> str:
    match = re.search(rf"\bfun\s+{re.escape(name)}\s*\(", source)
    assert match is not None, f"Kotlin function {name} not found"
    opening = source.find("{", match.end())
    assert opening >= 0, f"Kotlin function {name} has no body"
    return _brace_block(source, opening)


def _manifest_root() -> ET.Element:
    return ET.parse(MANIFEST).getroot()


def _main_activity(root: ET.Element) -> ET.Element:
    application = root.find("application")
    assert application is not None, "AndroidManifest.xml has no <application>"
    for activity in application.findall("activity"):
        if activity.get(f"{ANDROID}name") == ".MainActivity":
            return activity
    raise AssertionError("AndroidManifest.xml has no .MainActivity <activity>")


def test_manifest_declares_record_audio_and_voice_queries() -> None:
    """AC-3, AC-10: only INTERNET + RECORD_AUDIO and the voice queries."""
    manifest = _manifest_root()
    permissions = [
        element.get(f"{ANDROID}name") for element in manifest.findall("uses-permission")
    ]
    assert len(permissions) == 3, f"expected exactly three permissions, found {permissions}"
    assert set(permissions) == ALLOWED_PERMISSIONS, (
        f"uses-permission is {permissions}, expected {sorted(ALLOWED_PERMISSIONS)}"
    )

    queries = manifest.find("queries")
    assert queries is not None, "AndroidManifest.xml has no <queries>"
    intents = queries.findall("intent")
    actions = {
        action.get(f"{ANDROID}name")
        for intent in intents
        for action in intent.findall("action")
    }
    for action_name in VOICE_QUERY_ACTIONS:
        assert action_name in actions, f"<queries> lacks intent action {action_name}"
    process_text_intents = [
        intent
        for intent in intents
        if any(
            action.get(f"{ANDROID}name") == "android.intent.action.PROCESS_TEXT"
            for action in intent.findall("action")
        )
    ]
    assert process_text_intents, "no <intent> declares PROCESS_TEXT"
    assert any(
        "text/plain" in {data.get(f"{ANDROID}mimeType") for data in intent.findall("data")}
        for intent in process_text_intents
    ), "the PROCESS_TEXT query no longer carries the text/plain data"

    activity = _main_activity(manifest)
    share_filters = [
        intent_filter
        for intent_filter in activity.findall("intent-filter")
        if any(
            action.get(f"{ANDROID}name") == "android.intent.action.SEND"
            for action in intent_filter.findall("action")
        )
    ]
    assert share_filters, "MainActivity no longer has the ACTION_SEND share filter"
    assert any(
        "android.intent.category.DEFAULT"
        in {category.get(f"{ANDROID}name") for category in filter_.findall("category")}
        and "text/plain" in {data.get(f"{ANDROID}mimeType") for data in filter_.findall("data")}
        for filter_ in share_filters
    ), "the ACTION_SEND share filter lost CATEGORY_DEFAULT or text/plain"


def test_permission_is_requested_only_from_the_mic_start_path() -> None:
    """AC-3: request RECORD_AUDIO only inside startDictation, never at launch."""
    bridge = _read(VOICE_BRIDGE)
    activity = _read(MAIN_ACTIVITY)

    calls = bridge.count("requestPermissions")
    assert calls == 1, f"VoiceBridge.kt calls requestPermissions {calls} times, expected 1"
    start_body = _kotlin_function(bridge, "startDictation")
    assert "requestPermissions" in start_body, (
        "VoiceBridge.kt requests permissions outside startDictation"
    )
    assert re.search(
        r"requestPermissions\s*\(\s*arrayOf\(\s*Manifest\.permission\.RECORD_AUDIO\s*\)",
        start_body,
    ), "startDictation does not request Manifest.permission.RECORD_AUDIO"
    assert "Manifest.permission.RECORD_AUDIO" in start_body

    assert not re.search(r"(?<![A-Za-z])requestPermissions", activity), (
        "MainActivity.kt requests a runtime permission itself"
    )
    assert "voiceBridge?.onRequestPermissionsResult(" in activity, (
        "MainActivity.kt does not forward onRequestPermissionsResult to VoiceBridge"
    )
    configure_body = _kotlin_function(activity, "configureFlutterEngine")
    assert "requestPermissions" not in configure_body, (
        "configureFlutterEngine requests a permission at launch"
    )
    assert "checkSelfPermission" not in configure_body, (
        "configureFlutterEngine checks microphone permission at launch"
    )

    handler = _kotlin_function(bridge, "onRequestPermissionsResult")
    assert "REQUEST_RECORD_AUDIO" in handler, "the handler ignores the request code"
    assert "PERMISSION_DENIED" in handler, (
        "the handler does not answer permissionDenied when the grant is denied"
    )
    assert "grantResults" in handler, "the handler does not read grantResults"

    register_body = _kotlin_function(bridge, "register")
    assert "setMethodCallHandler" in register_body, "register() installs no method handler"
    assert "setStreamHandler" in register_body, "register() installs no stream handler"
    for forbidden in (
        "requestPermissions",
        "checkSelfPermission",
        "createSpeechRecognizer",
    ):
        assert forbidden not in register_body, (
            f"register() must only install handlers, not call {forbidden}"
        )


def test_voice_channel_contract_agrees_between_kotlin_and_dart() -> None:
    """AC-9: Kotlin and Dart agree on every channel, method, key and reason."""
    dart = _read(VOICE_DART)
    kotlin = _read(VOICE_BRIDGE)
    activity = _read(MAIN_ACTIVITY)

    for name, source in (("voice.dart", dart), ("VoiceBridge.kt", kotlin)):
        for channel in CHANNEL_NAMES:
            assert f"'{channel}'" in source or f'"{channel}"' in source, (
                f"{name} does not name the {channel} channel"
            )
        for method in CHANNEL_METHODS:
            assert f"'{method}'" in source or f'"{method}"' in source, (
                f"{name} does not name the {method} method"
            )
        for key in CHANNEL_KEYS:
            assert f"'{key}'" in source or f'"{key}"' in source, (
                f"{name} does not carry the {key!r} argument key"
            )
        for event_type in EVENT_TYPES:
            assert f"'{event_type}'" in source or f'"{event_type}"' in source, (
                f"{name} does not name the {event_type!r} event type"
            )

    for reason in FAILURE_REASONS:
        assert f'"{reason}"' in kotlin, (
            f"VoiceBridge.kt does not name the VoiceFailureReason {reason!r}"
        )
    for token in (
        "SpeechRecognizer",
        "TextToSpeech",
        "isRecognitionAvailable",
        "queryIntentServices",
        "setLanguage",
        "UtteranceProgressListener",
    ):
        assert token in kotlin, f"VoiceBridge.kt does not use {token}"

    assert "VoiceBridge(" in activity, "MainActivity does not construct VoiceBridge"
    assert ".register()" in activity, "MainActivity does not register VoiceBridge"
    cleanup_body = _kotlin_function(activity, "cleanUpFlutterEngine")
    assert "dispose()" in cleanup_body, (
        "cleanUpFlutterEngine does not dispose VoiceBridge"
    )
    for signature in DESIGN_SIGNATURES:
        assert signature in kotlin, (
            f"VoiceBridge.kt lacks the design signature {signature!r}"
        )


def test_no_server_voice_route_or_new_dart_dependency() -> None:
    """AC-10: no new Dart dependency, no Gradle implementation, no server voice code."""
    pubspec = yaml.safe_load(_read(PUBSPEC))
    assert isinstance(pubspec, dict), "pubspec.yaml did not parse to a mapping"
    dependencies = pubspec.get("dependencies")
    assert isinstance(dependencies, dict), "pubspec.yaml has no dependencies mapping"
    dependency_names = set(dependencies) - {"flutter"}
    assert dependency_names == EXPECTED_DEPENDENCIES, (
        f"mobile dependencies changed: {sorted(dependency_names)}"
    )
    dev_dependencies = pubspec.get("dev_dependencies")
    assert isinstance(dev_dependencies, dict), "pubspec.yaml has no dev_dependencies mapping"
    dev_names = set(dev_dependencies) - {"flutter_test"}
    assert dev_names == EXPECTED_DEV_DEPENDENCIES, (
        f"mobile dev dependencies changed: {sorted(dev_names)}"
    )

    gradle = _read(BUILD_GRADLE)
    assert not re.search(r"^\s*implementation\s*\(", gradle, re.MULTILINE), (
        "app/build.gradle.kts adds a Gradle implementation dependency"
    )

    assert SERVER_SRC.is_dir(), f"{SERVER_SRC} does not exist"
    offenders: list[str] = []
    for path in sorted(SERVER_SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        match = SERVER_VOICE_WORD.search(text)
        if match is not None:
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(ROOT)}:{line}:{match.group(0)}")
    assert not offenders, "server voice tokens found: " + ", ".join(offenders)

    manifest = _manifest_root()
    permissions = [
        element.get(f"{ANDROID}name") for element in manifest.findall("uses-permission")
    ]
    assert set(permissions) <= ALLOWED_PERMISSIONS, (
        f"manifest permissions exceed INTERNET + RECORD_AUDIO + POST_NOTIFICATIONS: {permissions}"
    )


def test_mobile_ci_runs_analyze_test_and_build_apk() -> None:
    """AC-9: the mobile CI job stays analyze, test and release APK."""
    workflow = yaml.safe_load(_read(WORKFLOW))
    assert isinstance(workflow, dict), "ci.yml did not parse to a mapping"
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict), "ci.yml has no jobs mapping"
    mobile_job = jobs.get("mobile")
    assert isinstance(mobile_job, dict), ".github/workflows/ci.yml has no `mobile` job"
    steps = mobile_job.get("steps")
    assert isinstance(steps, list), "the mobile CI job has no steps"
    defaults = mobile_job.get("defaults") or {}
    run_defaults = defaults.get("run") or {}
    default_working_directory = run_defaults.get("working-directory")
    commands: list[str] = []
    for step in steps:
        if not isinstance(step, dict) or "run" not in step:
            continue
        working_directory = step.get("working-directory", default_working_directory)
        assert working_directory == "mobile", (
            f"mobile CI step runs outside mobile/: {working_directory!r}"
        )
        commands.append(str(step["run"]))
    joined = "\n".join(commands)
    for command in ("flutter analyze", "flutter test", "flutter build apk --release"):
        assert command in joined, f"the mobile CI job does not run `{command}`"


def _traceability_rows() -> dict[str, tuple[str, str]]:
    text = _read(SPEC)
    sections = text.split("## Traceability", 1)
    assert len(sections) == 2, "docs/specs/mobile-voice.md has no ## Traceability"
    section = sections[1].split("\n## ", 1)[0]
    rows: dict[str, tuple[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"AC-\d+", cells[0]):
            rows[cells[0]] = (cells[1], cells[2])
    return rows


def _mobile_tests(ac_id: str, cell: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for part in cell.split(";"):
        match = MOBILE_TEST_ENTRY.fullmatch(part.strip())
        assert match is not None, (
            f"{ac_id}: cannot parse mobile test entry {part.strip()!r}"
        )
        entries.append((match["path"], match["name"]))
    assert entries, f"{ac_id}: names no mobile test"
    return entries


def _strip_dart_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", source)


def _dart_test_names(source: str) -> set[str]:
    names: set[str] = set()
    for match in DART_TEST_CALL.finditer(_strip_dart_comments(source)):
        names.add(match.group(1) or match.group(2))
    return names


def _assert_ci_runs_flutter_test() -> None:
    workflow = yaml.safe_load(_read(WORKFLOW))
    assert isinstance(workflow, dict), "ci.yml did not parse to a mapping"
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict), "ci.yml has no jobs mapping"
    mobile_job = jobs.get("mobile")
    assert isinstance(mobile_job, dict), ".github/workflows/ci.yml has no `mobile` job"
    steps = mobile_job.get("steps")
    assert isinstance(steps, list), "the mobile CI job has no steps"
    commands = "\n".join(
        str(step.get("run", "")) for step in steps if isinstance(step, dict)
    )
    assert "flutter test" in commands, "the mobile CI job does not run `flutter test`"


@pytest.mark.parametrize("ac_id", [f"AC-{i}" for i in range(1, 11)])
def test_the_acceptance_criterion_names_a_mobile_test_that_exists(ac_id: str) -> None:
    """Every Dart test the spec names for *ac_id* exists, and CI runs the suite."""
    rows = _traceability_rows()
    assert ac_id in rows, f"the Traceability table has no row for {ac_id}"
    tests_cell, mobile_cell = rows[ac_id]
    assert tests_cell.strip(), f"{ac_id}: the Tests column is empty"
    assert mobile_cell.strip(), f"{ac_id}: the mobile test column is empty"
    if mobile_cell.strip() in NO_MOBILE_TEST:
        assert ac_id == "AC-10", f"{ac_id}: only AC-10 may omit a mobile test"
        entries: list[tuple[str, str]] = []
    else:
        entries = _mobile_tests(ac_id, mobile_cell)
    for relative, name in entries:
        path = ROOT / relative
        assert path.is_file(), f"{ac_id}: {relative} does not exist"
        names = _dart_test_names(_read(path))
        assert name in names, f"{ac_id}: {relative} has no test named {name!r}"
    _assert_ci_runs_flutter_test()
