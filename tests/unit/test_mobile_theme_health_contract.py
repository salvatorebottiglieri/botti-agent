"""The persisted theme and per-component health history contract, pinned from the repo files.

The feature is Dart-only apart from this Python bridge: the app's own suits in
``mobile/test/theme_persistence_test.dart`` and ``mobile/test/health_history_test.dart``
run under the ``mobile`` CI job's ``flutter test``, which the workflow harness's
``check_traceability.py`` guard cannot resolve from Python nodeids. This module
therefore reads the spec's ``## Traceability`` table and asserts every Dart
test named there exists in the named file, pins the mobile CI commands, and
checks the four system invariants N-1..N-4 against the real ``mobile/lib``
sources.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MOBILE = ROOT / "mobile"
LIB = MOBILE / "lib"
SPEC = ROOT / "docs" / "specs" / "mobile-theme-health.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
THEME_STORE = LIB / "src" / "storage" / "theme_store.dart"
PAIRING_STORE = LIB / "src" / "storage" / "pairing_store.dart"
TABS = LIB / "src" / "state" / "tabs.dart"
PROVIDERS = LIB / "src" / "state" / "providers.dart"
HEALTH_HISTORY = LIB / "src" / "state" / "health_history.dart"
FORMAT = LIB / "src" / "ui" / "format.dart"
STATUS_SCREEN = LIB / "src" / "ui" / "status_screen.dart"
THEME = LIB / "design" / "theme.dart"
APP = LIB / "app.dart"
MAIN = LIB / "main.dart"
PUBSPEC = MOBILE / "pubspec.yaml"
DESIGN_SYSTEM_TEST = MOBILE / "test" / "design_system_test.dart"

#: The dependency set shipped before #255; the feature adds no dependency.
EXPECTED_DEPS = {
    "http",
    "flutter_riverpod",
    "flutter_secure_storage",
    "shared_preferences",
    "url_launcher",
    "flutter_local_notifications",
    "unifiedpush",
}
EXPECTED_DEV_DEPS = {"flutter_lints"}

#: The design system's raw-widget-number patterns (mobile/test/design_system_test.dart).
MAGIC_NUMBER_PATTERNS = (
    r"EdgeInsets\.(?:all|only|symmetric|fromLTRB)\([^;]*?\b\d+(?:\.\d+)?\b",
    r"SizedBox\((?:(?:width|height):\s*)?\d",
    r"Container\([^;]*?(?:width|height):\s*\d",
    r"Duration\((?:milliseconds|seconds|minutes):\s*\d",
    r"fontSize:\s*\d",
    r"BorderRadius\.circular\(\s*\d",
    r"Border\.(?:all|symmetric)\([^;]*?width:\s*\d",
    r"Icon\([^;]*?size:\s*\d",
    r"strokeWidth:\s*\d",
    r"(?:minHeight|minWidth|maxWidth|maxHeight):\s*\d",
    r"(?:spacing|runSpacing):\s*\d",
    r"Transform\.scale\([^;]*?scale:\s*(?!1\b)\d",
)


def _read(path: Path) -> str:
    assert path.is_file(), f"{path} does not exist"
    return path.read_text(encoding="utf-8")


# ─── Dart source helpers ────────────────────────────────────────────────────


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


def _dart_class(source: str, name: str) -> str:
    match = re.search(
        rf"(?:abstract\s+)?(?:interface\s+)?(?:final\s+)?class\s+{re.escape(name)}\b[^{{]*\{{",
        source,
    )
    assert match is not None, f"Dart class {name} not found"
    return _brace_block(source, match.end() - 1)


def _dart_body(source: str, pattern: str) -> str:
    """The expression or brace body after the declaration matching *pattern*."""
    match = re.search(pattern, source)
    assert match is not None, f"Dart declaration {pattern!r} not found"
    rest = source[match.end() :]
    arrow = rest.find("=>")
    brace = rest.find("{")
    if arrow >= 0 and (brace < 0 or arrow < brace):
        end = rest.find(";", arrow)
        assert end >= 0, f"Dart declaration {pattern!r} has no ';'"
        return rest[arrow + 2 : end]
    assert brace >= 0, f"Dart declaration {pattern!r} has no body"
    return _brace_block(source, match.end() + brace)


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text)


# ─── Traceability table parsing ─────────────────────────────────────────────


def _traceability_rows() -> dict[str, dict[str, str]]:
    text = _read(SPEC)
    parts = text.split("## Traceability", 1)
    assert len(parts) == 2, "docs/specs/mobile-theme-health.md has no ## Traceability"
    section = parts[1].split("\n## ", 1)[0]
    rows: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"AC-\d+", cells[0]):
            rows[cells[0]] = {"tests": cells[1], "mobile": cells[2], "nfr": cells[3]}
    return rows


def _invariant_rows() -> dict[str, dict[str, str]]:
    text = _read(SPEC)
    parts = text.split("### System invariants", 1)
    assert len(parts) == 2, "docs/specs/mobile-theme-health.md has no ### System invariants"
    section = parts[1].split("\n## ", 1)[0]
    rows: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"N-\d+", cells[0]):
            rows[cells[0]] = {
                "law": cells[1],
                "negation": cells[2],
                "verified": cells[3],
                "scope": cells[4] if len(cells) > 4 else "local",
            }
    return rows


def _unescape(raw: str) -> str:
    return re.sub(r"\\(.)", r"\1", raw)


#: One entry of a traceability cell: `mobile/test/file.dart` — "test name".
MOBILE_TEST_ENTRY = re.compile(
    r'^`(?P<path>mobile/test/[^`]+\.dart)`\s+—\s+"(?P<name>(?:\\.|[^"\\])*)"$'
)

#: A Dart `test(...)` / `testWidgets(...)` call and its string-literal name,
#: supporting an apostrophe inside a double-quoted name and escaped quotes.
_DART_TEST_CALL = re.compile(
    r"""(?<![\w$])(?:test|testWidgets)\s*\(\s*(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')""",
    re.DOTALL,
)


def _dart_test_names(source: str) -> set[str]:
    names: set[str] = set()
    for match in _DART_TEST_CALL.finditer(source):
        line_start = source.rfind("\n", 0, match.start()) + 1
        if "//" in source[line_start : match.start()]:
            continue
        raw = match.group(1) if match.group(1) is not None else match.group(2)
        names.add(_unescape(raw))
    return names


def _mobile_test_entries(ac_id: str, cell: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for part in cell.split(";"):
        part = part.strip()
        match = MOBILE_TEST_ENTRY.fullmatch(part)
        assert match is not None, f"{ac_id}: cannot parse mobile test entry {part!r}"
        entries.append((match["path"], _unescape(match["name"])))
    assert entries, f"{ac_id}: names no mobile test"
    return entries


def _assert_mobile_tests_exist_for(ac_id: str) -> None:
    rows = _traceability_rows()
    assert ac_id in rows, f"traceability has no row for {ac_id}"
    for relative, name in _mobile_test_entries(ac_id, rows[ac_id]["mobile"]):
        path = ROOT / relative
        assert path.is_file(), f"{ac_id}: {relative} does not exist"
        names = _dart_test_names(_read(path))
        assert name in names, f"{ac_id}: {relative} has no test named {name!r}"


def _assert_mobile_checks() -> None:
    workflow = yaml.safe_load(_read(CI))
    mobile_job = workflow["jobs"].get("mobile")
    assert mobile_job is not None, ".github/workflows/ci.yml has no `mobile` job"
    commands = "\n".join(step.get("run", "") for step in mobile_job["steps"])
    for command in (
        "flutter analyze",
        "flutter test",
        "flutter build apk --release",
    ):
        assert command in commands, f"the mobile CI job does not run `{command}`"
    working_directory = mobile_job.get("defaults", {}).get("run", {}).get("working-directory")
    assert working_directory == "mobile", "the mobile CI job does not run in mobile/"


def _assert_invariant_row(nfr_id: str, test_name: str) -> dict[str, str]:
    rows = _invariant_rows()
    assert nfr_id in rows, f"System invariants has no row {nfr_id}"
    row = rows[nfr_id]
    assert row["law"] and row["negation"], f"{nfr_id} lacks a law or negation"
    assert row["scope"] == "local", f"{nfr_id} scope is {row['scope']!r}, not local"
    assert test_name in row["verified"], f"{nfr_id} does not name {test_name} in Verified in"
    return row


@pytest.mark.parametrize("ac_id", [f"AC-{n}" for n in range(1, 13)])
def test_the_acceptance_criterion_names_a_mobile_test_that_exists(ac_id: str) -> None:
    """Every Dart test the spec names for *ac_id* exists, and CI runs the suite."""
    _assert_mobile_tests_exist_for(ac_id)
    _assert_mobile_checks()


# ─── Invariant N-1 ──────────────────────────────────────────────────────────


def test_invariant_n1_theme_survives_unpair_and_restores_first_frame() -> None:
    """N-1: ``cortex.theme_mode`` survives unpair and feeds the first frame and overlay."""
    _assert_invariant_row("N-1", "test_invariant_n1_theme_survives_unpair_and_restores_first_frame")

    theme_store = _read(THEME_STORE)
    device = _dart_class(theme_store, "DeviceThemeStore")
    assert "static const String themeKey = 'cortex.theme_mode';" in device
    assert "static const String lightValue = 'light';" in device
    assert "static const String darkValue = 'dark';" in device

    load = _dart_body(device, r"ThemeMode\s+load\s*\([^)]*\)")
    assert "getString(themeKey)" in load
    assert "stored == lightValue ? ThemeMode.light : ThemeMode.dark" in load
    save = _dart_body(device, r"Future<void>\s+save\s*\([^)]*\)")
    assert "setString(themeKey" in save
    assert "mode == ThemeMode.light ? lightValue : darkValue" in save

    # One awaited SharedPreferences feeds both stores and both provider overrides,
    # and the initial overlay style is derived from the stored theme before runApp.
    main = _read(MAIN)
    assert main.count("SharedPreferences.getInstance()") == 1
    assert "DevicePairingStore(preferences: preferences)" in main
    assert "DeviceThemeStore(preferences: preferences)" in main
    assert "pairingStoreProvider.overrideWithValue(pairingStore)" in main
    assert "themeStoreProvider.overrideWithValue(themeStore)" in main
    assert "SystemChrome.setSystemUIOverlayStyle(" in main
    assert "themeStore.load() == ThemeMode.light ? Brightness.light : Brightness.dark" in main
    assert main.index("SharedPreferences.getInstance()") < main.index("themeStore.load()")
    assert main.index("SystemChrome.setSystemUIOverlayStyle(") < main.index("runApp(")

    # First frame: the controller's build reads the store synchronously.
    controller = _dart_class(_read(TABS), "ThemeModeController")
    build = _dart_body(controller, r"ThemeMode\s+build\s*\([^)]*\)")
    assert "ref.read(themeStoreProvider).load()" in build
    app = _read(APP)
    assert "ref.watch(themeModeProvider)" in app
    assert "themeMode: mode" in app

    # Unpairing clears only the pairing keys: the theme store has its own key,
    # never references the pairing keys, and the pairing store never names the theme.
    assert "cortex.base_url" not in theme_store and "cortex.token" not in theme_store
    assert "PairingStore" not in theme_store and "FlutterSecureStorage" not in theme_store
    assert ".remove(" not in theme_store
    pairing = _read(PAIRING_STORE)
    assert "remove(urlKey)" in pairing and "_secure.delete(key: tokenKey)" in pairing
    assert "themeKey" not in pairing and "cortex.theme_mode" not in pairing

    theme = _read(THEME)
    assert "overlayStyle(Brightness brightness)" in theme
    assert "brightness == Brightness.light ? Brightness.dark : Brightness.light" in theme


# ─── Invariant N-2 ──────────────────────────────────────────────────────────


def test_invariant_n2_dark_fallback_and_failed_write_keeps_choice() -> None:
    """N-2: missing/unknown/unavailable resolves dark; a failed write keeps the mode."""
    _assert_invariant_row("N-2", "test_invariant_n2_dark_fallback_and_failed_write_keeps_choice")

    theme_store = _read(THEME_STORE)
    device = _dart_class(theme_store, "DeviceThemeStore")
    load = _dart_body(device, r"ThemeMode\s+load\s*\([^)]*\)")
    assert "stored == lightValue ? ThemeMode.light : ThemeMode.dark" in load

    save = _dart_body(device, r"Future<void>\s+save\s*\([^)]*\)")
    assert "try {" in save and "catch (_)" in save
    assert "setString(themeKey" in save
    assert save.index("try {") < save.index("setString(themeKey") < save.index("catch (_)")
    assert "throw" not in save and "rethrow" not in save

    memory = _dart_class(theme_store, "MemoryThemeStore")
    assert "MemoryThemeStore({ThemeMode initial = ThemeMode.dark})" in memory
    assert "ThemeMode load() => _mode;" in memory
    assert "_mode = mode;" in memory

    # Unavailable storage: main's catch builds the in-memory dark store.
    main = _read(MAIN)
    catch_start = main.index("} catch (_) {")
    catch_block = main[catch_start : main.index("}", main.index("MemoryThemeStore();")) + 1]
    assert "DevicePairingStore()" in catch_block
    assert "MemoryThemeStore()" in catch_block

    # A failed write never changes the in-memory state: state is set first, then
    # persistence runs and swallows the failure.
    controller = _dart_class(_read(TABS), "ThemeModeController")
    toggle = _dart_body(controller, r"void\s+toggle\s*\([^)]*\)")
    assert "state == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark" in toggle
    set_body = _dart_body(controller, r"void\s+set\s*\([^)]*\)")
    assert "state = mode;" in set_body and "unawaited(_persist(mode));" in set_body
    assert set_body.index("state = mode;") < set_body.index("unawaited(_persist(mode));")
    persist = _dart_body(controller, r"Future<void>\s+_persist\s*\([^)]*\)")
    assert "try {" in persist and "catch (_)" in persist
    assert "await ref.read(themeStoreProvider).save(mode);" in persist
    assert persist.index("try {") < persist.index(".save(mode)") < persist.index("catch (_)")
    assert "throw" not in persist and "rethrow" not in persist

    # shared_preferences was already a dependency and no new dependency was added.
    pubspec = yaml.safe_load(_read(PUBSPEC))
    deps = set(pubspec["dependencies"]) - {"flutter"}
    assert deps == EXPECTED_DEPS, f"dependencies are {sorted(deps)}"
    assert "shared_preferences" in deps
    dev_deps = set(pubspec.get("dev_dependencies", {})) - {"flutter_test"}
    assert dev_deps == EXPECTED_DEV_DEPS, f"dev dependencies are {sorted(dev_deps)}"


# ─── Invariant N-3 ──────────────────────────────────────────────────────────


def test_invariant_n3_history_capped_records_on_success_and_clears_on_pairing() -> None:
    """N-3: capacity 12, record on success only, clear on pairing save/unpair."""
    _assert_invariant_row("N-3", "test_invariant_n3_history_capped_records_on_success_and_clears_on_pairing")

    history_source = _read(HEALTH_HISTORY)
    constants = _dart_class(history_source, "CortexHealthHistory")
    assert "static const int capacity = 12;" in constants
    assert "static const double minLatencyDeltaMs = 0.5;" in constants

    history = _dart_class(history_source, "HealthHistory")
    record = _dart_body(history, r"HealthHistory\s+record\s*\([^)]*\)")
    assert "if (health.components.isEmpty) return this;" in record
    assert "final existing = next[component.name] ?? const <HealthSample>[];" in record
    assert "appended.length > CortexHealthHistory.capacity" in record
    assert "sublist(appended.length - CortexHealthHistory.capacity)" in record
    clear = _dart_body(history, r"HealthHistory\s+clear\s*\([^)]*\)")
    assert "const HealthHistory()" in clear

    providers = _read(PROVIDERS)
    assert (
        "final NotifierProvider<HealthHistoryController, HealthHistory> healthHistoryProvider ="
        in providers
    )
    health_controller = _dart_class(providers, "HealthController")
    build = _dart_body(health_controller, r"Future<Health>\s+build\s*\([^)]*\)")
    assert "final health = await ref.read(cortexApiProvider).health();" in build
    assert "ref.read(healthHistoryProvider.notifier).record(health);" in build
    assert build.index("await ref.read(cortexApiProvider).health()") < build.index(".record(health)")
    assert "catch" not in build and "onError" not in build

    refresh = _dart_body(health_controller, r"Future<void>\s+refresh\s*\([^)]*\)")
    assert "state = const AsyncValue<Health>.loading();" in refresh
    assert "final result = await AsyncValue.guard(() => ref.read(cortexApiProvider).health());" in refresh
    guarded_record = re.search(
        r"if \(result\.hasValue\)\s*\{\s*ref\.read\(healthHistoryProvider\.notifier\)\.record\(result\.requireValue\);\s*\}",
        refresh,
    )
    assert guarded_record is not None, "refresh() must record only inside the hasValue branch"
    assert refresh.count(".record(") == 1
    assert refresh.index("AsyncValue.guard") < refresh.index("if (result.hasValue)")
    assert "state = result;" in refresh
    assert "catch" not in refresh and "onError" not in refresh

    pairing = _dart_class(providers, "PairingController")
    save = _dart_body(pairing, r"Future<void>\s+save\s*\([^)]*\)")
    assert "await _store.save(pairing);" in save
    assert "ref.read(healthHistoryProvider.notifier).clear();" in save
    assert save.index("await _store.save(pairing);") < save.index(
        "ref.read(healthHistoryProvider.notifier).clear();"
    )
    unpair = _dart_body(pairing, r"Future<void>\s+unpair\s*\([^)]*\)")
    assert "await _store.clear();" in unpair
    assert "ref.read(healthHistoryProvider.notifier).clear();" in unpair
    assert unpair.index("await _store.clear();") < unpair.index(
        "ref.read(healthHistoryProvider.notifier).clear();"
    )


# ─── Invariant N-4 ──────────────────────────────────────────────────────────


def test_invariant_n4_caption_threshold_exact_forms_and_tokens_only() -> None:
    """N-4: caption from two samples, exact forms, design tokens only."""
    _assert_invariant_row("N-4", "test_invariant_n4_caption_threshold_exact_forms_and_tokens_only")

    history = _dart_class(_read(HEALTH_HISTORY), "HealthHistory")
    trend = _dart_body(history, r"ComponentTrend\?\s+trendFor\s*\([^)]*\)")
    assert "if (samples == null || samples.length < 2) return null;" in trend
    assert "latencyDeltaMs.abs() < CortexHealthHistory.minLatencyDeltaMs" in trend
    assert "LatencyTrend.unchanged" in trend and "LatencyTrend.faster" in trend
    assert "LatencyTrend.slower" in trend

    caption = _dart_body(_read(FORMAT), r"String\s+trendCaption\s*\([^)]*\)")
    for fragment in (
        "'last change: $previous → ${trend.status}, '",
        "'$ago ${ago == 1 ? 'check' : 'checks'} ago'",
        "'stable ${trend.status} for ${trend.checks} '",
        "'${trend.checks == 1 ? 'check' : 'checks'}'",
        "if (delta == null || latencyTrend == null) return statusPart;",
        "LatencyTrend.unchanged => 'unchanged'",
        "LatencyTrend.faster => '${formatDuration(delta.abs())} faster'",
        "LatencyTrend.slower => '${formatDuration(delta.abs())} slower'",
        "return '$statusPart · $suffix';",
    ):
        normalized = _normalize_whitespace(caption)
        assert _normalize_whitespace(fragment) in normalized, f"trendCaption misses {fragment!r}"

    status = _read(STATUS_SCREEN)
    screen = _dart_class(status, "StatusScreen")
    assert "ref.watch(healthHistoryProvider)" in screen
    assert "history.trendFor(component.name)" in screen
    assert "trend: history.trendFor(component.name)" in screen
    row = _dart_class(status, "ComponentRow")
    assert "final ComponentTrend? trend;" in row
    assert "if (trend != null)" in row
    assert "trendCaption(trend)" in row
    assert "context.cortexText.labelSmall?.copyWith(color: colors.textMuted)" in row
    assert "SizedBox(height: CortexSpace.xs)" in row

    offenders = []
    for number, line in enumerate(status.splitlines(), 1):
        code = line.split("//", 1)[0]
        if re.match(r"^\s*(?:static\s+)?const\s+[^=]*=", code):
            continue
        if any(re.search(pattern, code) for pattern in MAGIC_NUMBER_PATTERNS):
            offenders.append(f"status_screen.dart:{number}: {line.strip()}")
    assert not offenders, "raw widget numbers outside tokens:\n" + "\n".join(offenders)

    scanner = _read(DESIGN_SYSTEM_TEST)
    assert "no magic numbers outside lib/design" in scanner
    assert "no widget file carries a raw construction number" in scanner
    assert "nonDesignSources()" in scanner and "magicNumberPatterns" in scanner
