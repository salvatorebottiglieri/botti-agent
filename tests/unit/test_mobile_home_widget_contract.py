"""The launcher shortcuts and home widget contract, pinned from the repo files.

The Android/Kotlin side has no Android test source set, so its half of the
contract is read here: the shortcut declarations and manifest entries (AC-1,
AC-4, AC-15), the native widget resources and token parity (AC-7, AC-15), the
token boundary and the native preference ownership (AC-9, AC-11), the bounded
refresh path and the existing unauthenticated ``GET /health`` route (AC-12,
AC-17), and the Dart tests the spec's traceability table names for each
acceptance criterion. The system invariants N-1..N-19 are checked against the
real ``mobile/lib`` layout, imports, Kotlin and resources.
"""

from __future__ import annotations

import ast
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MOBILE = ROOT / "mobile"
LIB = MOBILE / "lib"
ANDROID_MAIN = MOBILE / "android" / "app" / "src" / "main"
KOTLIN_DIR = ANDROID_MAIN / "kotlin" / "com" / "cortex" / "cortex_mobile"
RES = ANDROID_MAIN / "res"
SPEC = ROOT / "docs" / "specs" / "mobile-home-widget.md"
DESIGN = ROOT / "docs" / "design" / "mobile-home-widget.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
CONTRACT = Path(__file__).resolve()
DEMO = ROOT / "tests" / "app" / "demo" / "mobile-home-widget.py"
DEMO_TEST = MOBILE / "test" / "widget_demo_test.dart"
ANDROID = "{http://schemas.android.com/apk/res/android}"

KOTLIN_FILES = (
    "MainActivity.kt",
    "LaunchIntents.kt",
    "WidgetChannel.kt",
    "WidgetSnapshot.kt",
    "WidgetHealthClient.kt",
    "CortexWidgetProvider.kt",
    "VoiceBridge.kt",
)

#: The declared Dart areas and the edges the module map allows.
AREA_ROOTS = {
    "main": "lib/main.dart",
    "app": "lib/app.dart",
    "design": "lib/design",
    "api": "lib/src/api",
    "platform": "lib/src/platform",
    "state": "lib/src/state",
    "storage": "lib/src/storage",
    "ui": "lib/src/ui",
}
ALLOWED_EDGES = {
    "main": {"app", "design", "state", "storage"},
    "app": {"design", "state", "ui"},
    "ui": {"design", "api", "platform", "state", "storage"},
    "state": {"api", "platform", "storage", "design"},
    "platform": {"design"},
    "api": set(),
    "storage": set(),
    "design": set(),
}
EXPECTED_SHORTCUTS = {
    "new_chat": ("shortcut_new_chat", "New chat", "chat"),
    "goals": ("shortcut_goals", "Goals", "goals"),
    "status": ("shortcut_status", "Status", "status"),
}
WIDGET_DART_FILES = (
    "lib/src/platform/widget_bridge.dart",
    "lib/src/state/widget_presence.dart",
    "lib/src/state/presence.dart",
)
# Home widget added no dependency; mobile-notifications (#249) added the two push plugins.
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
FORBIDDEN_FEATURE_TEST_TOKENS = ("MethodChannel(", "SystemLaunchSource(", "SystemWidgetBridge(")
POLL_BANNED = ("AlarmManager", "JobScheduler", "WorkManager", "postDelayed", "scheduleAtFixedRate")


def _read(path: Path) -> str:
    assert path.is_file(), f"{path} does not exist"
    return path.read_text(encoding="utf-8")


def _kotlin(name: str) -> str:
    return _read(KOTLIN_DIR / name)


def _res(relative: str) -> str:
    return _read(RES / relative)


def _lib_sources() -> dict[str, str]:
    return {
        path.relative_to(MOBILE).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(LIB.rglob("*.dart"))
    }


def _kotlin_sources() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(KOTLIN_DIR.glob("*.kt"))}


def _xml_sources() -> dict[str, str]:
    return {
        path.relative_to(ANDROID_MAIN).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(RES.rglob("*.xml"))
    }


def _count(source: str, needle: str) -> int:
    return source.count(needle)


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


def _dart_method(source: str, name: str) -> str:
    match = re.search(
        rf"\b(?:void|Future<[^>]+>|bool|String\??|int|double|HomeTab\??|LaunchState|WidgetState)"
        rf"\s+{re.escape(name)}\s*\(",
        source,
    )
    assert match is not None, f"Dart method {name} not found"
    rest = source[match.end() :]
    arrow = rest.find("=>")
    brace = rest.find("{")
    if arrow >= 0 and (brace < 0 or arrow < brace):
        return rest[arrow + 2 : rest.find(";", arrow)]
    assert brace >= 0, f"Dart method {name} has no body"
    return _brace_block(source, match.end() + brace)


def _normalize(path: str) -> str:
    parts: list[str] = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    return "/".join(parts)


def _area_of(lib_path: str) -> str | None:
    path = _normalize(lib_path)
    for area, root in AREA_ROOTS.items():
        if root.endswith(".dart"):
            if path == root:
                return area
        elif path.startswith(f"{root}/"):
            return area
    return None


_DART_DIRECTIVE = re.compile(r"""^\s*(?:import|export)\s+['"]([^'"]+)['"]""", re.MULTILINE)


def _imports_of(source: str) -> list[str]:
    return _DART_DIRECTIVE.findall(source)


def _resolve_import(from_path: str, specifier: str) -> str | None:
    if specifier.startswith("dart:"):
        return None
    if specifier.startswith("package:cortex_mobile/"):
        return _normalize(f"lib/{specifier[len('package:cortex_mobile/'):]}")
    if specifier.startswith("package:"):
        return None
    directory = from_path.rsplit("/", 1)[0] if "/" in from_path else ""
    return _normalize(f"{directory}/{specifier}")


def _disallowed_edges(sources: dict[str, str]) -> list[str]:
    offenders: list[str] = []
    for path, source in sources.items():
        from_area = _area_of(path)
        if from_area is None:
            offenders.append(f"{path} is not in a declared area")
            continue
        for specifier in _imports_of(source):
            target = _resolve_import(path, specifier)
            if target is None:
                continue
            to_area = _area_of(target)
            if to_area is None:
                offenders.append(f"{path} imports undeclared module {target}")
                continue
            if to_area == from_area:
                continue
            if to_area not in ALLOWED_EDGES[from_area]:
                offenders.append(f"{path} -> {target} ({from_area} -> {to_area})")
    return offenders


def _area_graph(sources: dict[str, str]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {area: set() for area in ALLOWED_EDGES}
    for path, source in sources.items():
        from_area = _area_of(path)
        if from_area is None:
            continue
        for specifier in _imports_of(source):
            target = _resolve_import(path, specifier)
            if target is None:
                continue
            to_area = _area_of(target)
            if to_area is None or to_area == from_area:
                continue
            graph[from_area].add(to_area)
    return graph


def _find_cycle(graph: dict[str, set[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, set())):
            status = state.get(nxt, 0)
            if status == 1:
                return [*stack[stack.index(nxt) :], nxt]
            if status == 0:
                cycle = visit(nxt)
                if cycle is not None:
                    return cycle
        stack.pop()
        state[node] = 2
        return None

    for node in graph:
        if state.get(node, 0) == 0:
            cycle = visit(node)
            if cycle is not None:
                return cycle
    return None


def _channel_offenders(sources: dict[str, str]) -> list[str]:
    return [
        path
        for path, source in sources.items()
        if not path.startswith("lib/src/platform/") and "MethodChannel(" in source
    ]


def _forbidden_feature_tokens(source: str) -> list[str]:
    return [token for token in FORBIDDEN_FEATURE_TEST_TOKENS if token in source]


def _token_offenders(sources: dict[str, str]) -> list[str]:
    offenders: list[str] = []
    word = re.compile(r"token", re.IGNORECASE)
    for path, source in sources.items():
        for needle in ("FlutterSecureStorage", "FlutterSharedPreferences", "cortex.token", "Authorization", "Bearer"):
            if needle in source:
                offenders.append(f"{path} references {needle}")
        if word.search(source):
            offenders.append(f"{path} mentions token")
    return offenders


def _dart_store_offenders(sources: dict[str, str]) -> list[str]:
    offenders: list[str] = []
    for path, source in sources.items():
        if "cortex_widget" in source:
            offenders.append(f"{path} names the native widget preferences")
        if "getSharedPreferences" in source:
            offenders.append(f"{path} calls getSharedPreferences")
        storage_owners = (
            "lib/src/storage/pairing_store.dart",
            "lib/src/storage/push_subscription_store.dart",
            "lib/src/storage/theme_store.dart",
            "lib/src/state/history_cache.dart",
            "lib/main.dart",
        )
        if path not in storage_owners and (
            "SharedPreferences" in source or "FlutterSecureStorage" in source
        ):
            offenders.append(f"{path} touches device storage directly")
        if path != "lib/src/storage/pairing_store.dart":
            for needle in ("FlutterSecureStorage", "cortex.token", "cortex.base_url"):
                if needle in source:
                    offenders.append(f"{path} references {needle}")
    return offenders


def _kotlin_prefs_owners(sources: dict[str, str]) -> list[str]:
    return [
        name
        for name, source in sources.items()
        if "getSharedPreferences" in source
        or '"cortex_widget"' in source
        or "SharedPreferences" in source
    ]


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
        names.add(match.group(1) or match.group(2))
    return names


def _traceability_rows() -> dict[str, dict[str, str]]:
    text = _read(SPEC)
    parts = text.split("## Traceability", 1)
    assert len(parts) == 2, "docs/specs/mobile-home-widget.md has no ## Traceability"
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
    assert len(parts) == 2, "docs/specs/mobile-home-widget.md has no ### System invariants"
    section = parts[1].split("### Architecture notes", 1)[0]
    rows: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"N-\d+", cells[0]):
            rows[cells[0]] = {"law": cells[1], "negation": cells[2], "verified": cells[3]}
    return rows


_MOBILE_TEST_ENTRY = re.compile(r'^`(?P<path>mobile/test/[^`]+\.dart)`\s*—\s*"(?P<name>[^"]+)"$')


def _mobile_test_entries(ac_id: str, cell: str) -> list[tuple[str, str]]:
    cell = cell.strip()
    if cell == "—":
        return []
    entries: list[tuple[str, str]] = []
    for part in cell.split(";"):
        match = _MOBILE_TEST_ENTRY.fullmatch(part.strip())
        assert match is not None, f"{ac_id}: cannot parse mobile test entry {part.strip()!r}"
        entries.append((match["path"], match["name"]))
    assert entries, f"{ac_id}: names no mobile test and no '—'"
    return entries


def _module_test_names() -> set[str]:
    tree = ast.parse(Path(CONTRACT).read_text(encoding="utf-8"))
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
    }


def _nfr_ids(row: dict[str, str]) -> list[str]:
    return re.findall(r"N-\d+", row["nfr"])


def _manifest_root() -> ET.Element:
    return ET.parse(ANDROID_MAIN / "AndroidManifest.xml").getroot()


def _manifest_activity(name: str = ".MainActivity") -> ET.Element:
    application = _manifest_root().find("application")
    assert application is not None, "AndroidManifest.xml has no <application>"
    for activity in application.findall("activity"):
        if activity.get(f"{ANDROID}name") == name:
            return activity
    raise AssertionError(f"AndroidManifest.xml has no activity {name}")


def _manifest_receiver(name: str = ".CortexWidgetProvider") -> ET.Element:
    application = _manifest_root().find("application")
    assert application is not None, "AndroidManifest.xml has no <application>"
    for receiver in application.findall("receiver"):
        if receiver.get(f"{ANDROID}name") == name:
            return receiver
    raise AssertionError(f"AndroidManifest.xml has no receiver {name}")


def _manifest_meta_data(element: ET.Element) -> dict[str, str]:
    return {
        node.get(f"{ANDROID}name", ""): node.get(f"{ANDROID}resource", "")
        for node in element.findall("meta-data")
    }


def _strings() -> dict[str, str]:
    root = ET.parse(RES / "values" / "strings.xml").getroot()
    return {
        node.get("name", ""): (node.text or "")
        for node in root.findall("string")
    }


def _colors() -> dict[str, str]:
    root = ET.parse(RES / "values" / "cortex_widget_tokens.xml").getroot()
    return {
        node.get("name", ""): (node.text or "").strip().upper()
        for node in root.findall("color")
    }


def _dimens() -> dict[str, str]:
    root = ET.parse(RES / "values" / "cortex_widget_tokens.xml").getroot()
    return {
        node.get("name", ""): (node.text or "").strip()
        for node in root.findall("dimen")
    }


def _shortcut_blocks() -> list[ET.Element]:
    root = ET.parse(RES / "xml" / "shortcuts.xml").getroot()
    return list(root.findall("shortcut"))


def _assert_shortcuts() -> None:
    shortcuts = _shortcut_blocks()
    assert len(shortcuts) == 3, f"shortcuts.xml declares {len(shortcuts)} shortcuts, not 3"
    ids = [node.get(f"{ANDROID}shortcutId") for node in shortcuts]
    assert ids == list(EXPECTED_SHORTCUTS), f"shortcut ids are {ids!r}"
    strings = _strings()
    for node in shortcuts:
        shortcut_id = node.get(f"{ANDROID}shortcutId")
        label_key, label, tab = EXPECTED_SHORTCUTS[shortcut_id]
        assert node.get(f"{ANDROID}enabled") == "true", f"{shortcut_id} is disabled"
        assert node.get(f"{ANDROID}icon") == "@mipmap/ic_launcher", f"{shortcut_id} icon"
        assert node.get(f"{ANDROID}shortcutShortLabel") == f"@string/{label_key}"
        assert node.get(f"{ANDROID}shortcutLongLabel") == f"@string/{label_key}"
        assert strings.get(label_key) == label, f"{label_key} is {strings.get(label_key)!r}"

        intents = node.findall("intent")
        assert len(intents) == 1, f"{shortcut_id} has {len(intents)} intents, not 1"
        intent = intents[0]
        assert intent.get(f"{ANDROID}action") == "android.intent.action.VIEW"
        assert intent.get(f"{ANDROID}data") == f"cortex://tab/{tab}", f"{shortcut_id} data URI"
        assert intent.get(f"{ANDROID}targetPackage") == "com.cortex.cortex_mobile"
        assert intent.get(f"{ANDROID}targetClass") == "com.cortex.cortex_mobile.MainActivity"


def _assert_manifest() -> None:
    manifest = _manifest_root()
    permissions = [node.get(f"{ANDROID}name") for node in manifest.findall("uses-permission")]
    assert permissions == [
        "android.permission.INTERNET",
        "android.permission.RECORD_AUDIO",
        "android.permission.POST_NOTIFICATIONS",
    ], f"permissions are {permissions!r}"

    activity = _manifest_activity()
    assert activity.get(f"{ANDROID}exported") == "true"
    assert activity.get(f"{ANDROID}launchMode") == "singleTop"
    meta = _manifest_meta_data(activity)
    assert meta.get("android.app.shortcuts") == "@xml/shortcuts", (
        "MainActivity does not attach the android.app.shortcuts meta-data"
    )
    filters = activity.findall("intent-filter")
    launcher_filters = [
        node
        for node in filters
        if any(
            action.get(f"{ANDROID}name") == "android.intent.action.MAIN"
            for action in node.findall("action")
        )
    ]
    assert len(launcher_filters) == 1, (
        f"MainActivity has {len(launcher_filters)} launcher intent filters"
    )
    launcher = launcher_filters[0]
    actions = {node.get(f"{ANDROID}name") for node in launcher.findall("action")}
    categories = {node.get(f"{ANDROID}name") for node in launcher.findall("category")}
    assert actions == {"android.intent.action.MAIN"}
    assert categories == {"android.intent.category.LAUNCHER"}
    assert "BROWSABLE" not in _read(ANDROID_MAIN / "AndroidManifest.xml"), (
        "the manifest exports a deep link; cortex:// stays internal"
    )
    assert "cortex://" not in _read(ANDROID_MAIN / "AndroidManifest.xml")
    assert not launcher.findall("data"), "the launcher filter carries a deep-link <data>"

    receiver = _manifest_receiver()
    assert receiver.get(f"{ANDROID}exported") == "false"
    receiver_actions = {
        node.get(f"{ANDROID}name") for node in receiver.findall("intent-filter/action")
    }
    assert "android.appwidget.action.APPWIDGET_UPDATE" in receiver_actions
    receiver_meta = _manifest_meta_data(receiver)
    assert receiver_meta.get("android.appwidget.provider") == "@xml/cortex_widget_info"


def _assert_widget_info() -> None:
    root = ET.parse(RES / "xml" / "cortex_widget_info.xml").getroot()
    assert root.tag == "appwidget-provider"
    attrs = {key.replace(ANDROID, "android:"): value for key, value in root.attrib.items()}
    assert attrs.get("android:minWidth") == "110dp", attrs
    assert attrs.get("android:minHeight") == "110dp", attrs
    assert attrs.get("android:updatePeriodMillis") == "0", (
        f"updatePeriodMillis is {attrs.get('android:updatePeriodMillis')!r}, not '0'"
    )
    assert attrs.get("android:initialLayout") == "@layout/cortex_widget"
    assert attrs.get("android:description") == "@string/widget_description"
    resize = attrs.get("android:resizeMode", "")
    assert "horizontal" in resize and "vertical" in resize
    assert attrs.get("android:targetCellWidth", "2") == "2"
    assert attrs.get("android:targetCellHeight", "2") == "2"


def _element_by_id(root: ET.Element, widget_id: str) -> ET.Element:
    matches = [node for node in root.iter() if node.get(f"{ANDROID}id") == widget_id]
    assert len(matches) == 1, f"expected one element with id {widget_id}, found {len(matches)}"
    return matches[0]


def _resolve_dp(value: str, dimens: dict[str, str]) -> int:
    if value.startswith("@dimen/"):
        key = value[len("@dimen/") :]
        assert key in dimens, f"unknown dimen {value}"
        value = dimens[key]
    assert value.endswith("dp"), f"{value!r} is not a dp dimension"
    return int(value[: -len("dp")])


def _assert_touch_target() -> None:
    dimens = _dimens()
    assert dimens.get("cortex_widget_touch_target") == "48dp", (
        f"cortex_widget_touch_target is {dimens.get('cortex_widget_touch_target')!r}"
    )
    layout = ET.parse(RES / "layout" / "cortex_widget.xml").getroot()
    refresh = _element_by_id(layout, "@+id/cortex_widget_refresh")
    attrs = {key.replace(ANDROID, "android:"): value for key, value in refresh.attrib.items()}
    assert refresh.tag == "TextView", f"refresh control is {refresh.tag}, not TextView"
    assert attrs.get("android:contentDescription") == "@string/widget_refresh_description"
    assert attrs.get("android:clickable") == "true"
    sizes: list[int] = []
    for attr in ("android:layout_width", "android:layout_height", "android:minWidth", "android:minHeight"):
        if attr in attrs:
            sizes.append(_resolve_dp(attrs[attr], dimens))
    assert sizes, "the refresh control declares no size"
    assert min(sizes) >= 48, f"the refresh target shrinks below 48 dp: {sizes}"


def _assert_layout() -> None:
    layout_text = _res("layout/cortex_widget.xml")
    root = ET.fromstring(layout_text)
    for widget_id in (
        "@+id/cortex_widget_root",
        "@+id/cortex_widget_mascot",
        "@+id/cortex_widget_ring",
        "@+id/cortex_widget_status",
        "@+id/cortex_widget_secondary",
        "@+id/cortex_widget_refresh",
    ):
        _element_by_id(root, widget_id)

    root_view = _element_by_id(root, "@+id/cortex_widget_root")
    assert root_view.get(f"{ANDROID}background") == "@drawable/cortex_widget_background"
    status = _element_by_id(root, "@+id/cortex_widget_status")
    secondary = _element_by_id(root, "@+id/cortex_widget_secondary")
    for view in (status, secondary):
        assert view.get(f"{ANDROID}ellipsize") == "end"
        assert view.get(f"{ANDROID}maxLines") == "1"
    for reference in (
        "@drawable/cortex_widget_background",
        "@dimen/cortex_widget_space_md",
        "@dimen/cortex_widget_mascot_size",
        "@dimen/cortex_widget_type_label",
        "@color/cortex_widget_text_muted",
        "@dimen/cortex_widget_type_caption",
        "@color/cortex_widget_text_secondary",
        "@dimen/cortex_widget_touch_target",
        "@dimen/cortex_widget_hairline",
    ):
        assert reference in layout_text, f"layout does not use {reference}"
    assert 'android:layout_height="1dp"' not in layout_text, "layout spacer carries a raw dp"
    assert not re.search(r"#[0-9A-Fa-f]{6,8}", layout_text), "layout carries a raw colour"


def _dart_colors_dark() -> dict[str, str]:
    source = _read(LIB / "design" / "tokens.dart")
    block = source.split("static const dark = CortexColors(", 1)[1].split("static const light", 1)[0]
    return {
        name: f"#{value.upper()}"
        for name, value in re.findall(r"(\w+):\s*Color\(0xFF([0-9A-Fa-f]{6})\)", block)
    }


def _dart_consts(class_name: str) -> dict[str, float]:
    source = _read(LIB / "design" / "tokens.dart")
    marker = f"abstract final class {class_name} {{"
    assert marker in source, f"tokens.dart has no {class_name}"
    block = source.split(marker, 1)[1].split("\n}", 1)[0]
    return {
        name: float(value)
        for name, value in re.findall(r"static const (?:double|int) (\w+) = ([0-9.]+);", block)
    }


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _expected_dimens() -> dict[str, str]:
    space = _dart_consts("CortexSpace")
    radius = _dart_consts("CortexRadius")
    size = _dart_consts("CortexSize")
    typography = _dart_consts("CortexType")
    return {
        "cortex_widget_space_xxs": f"{_num(space['xxs'])}dp",
        "cortex_widget_space_xs": f"{_num(space['xs'])}dp",
        "cortex_widget_space_sm": f"{_num(space['sm'])}dp",
        "cortex_widget_space_md": f"{_num(space['md'])}dp",
        "cortex_widget_space_lg": f"{_num(space['lg'])}dp",
        "cortex_widget_radius_lg": f"{_num(radius['lg'])}dp",
        "cortex_widget_hairline": f"{_num(size['hairline'])}dp",
        "cortex_widget_mascot_size": f"{_num(size['mascotInline'])}dp",
        "cortex_widget_touch_target": f"{_num(size['touchTarget'])}dp",
        "cortex_widget_type_label": f"{_num(typography['labelSize'])}sp",
        "cortex_widget_type_caption": f"{_num(typography['captionSize'])}sp",
    }


def _color_mismatches(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    return [
        f"{name}: expected {value}, got {actual.get(name)!r}"
        for name, value in expected.items()
        if actual.get(name) != value
    ]


def _assert_tokens_match_dart() -> None:
    dark = _dart_colors_dark()
    expected_colors = {
        f"cortex_widget_{_snake(name)}": dark[name]
        for name in (
            "canvas",
            "surface",
            "surfaceRaised",
            "outline",
            "textPrimary",
            "textSecondary",
            "textMuted",
            "accent",
            "success",
            "danger",
        )
    }
    mismatches = _color_mismatches(expected_colors, _colors())
    assert not mismatches, "; ".join(mismatches)

    expected_dimens = _expected_dimens()
    actual_dimens = _dimens()
    for name, value in expected_dimens.items():
        assert actual_dimens.get(name) == value, (
            f"{name}: expected {value}, got {actual_dimens.get(name)!r}"
        )
    assert actual_dimens["cortex_widget_touch_target"] == "48dp"
    assert actual_dimens["cortex_widget_mascot_size"] == "40dp"
    assert actual_dimens["cortex_widget_radius_lg"] == "16dp"

    # The scanner can fail: a mismatched token is reported.
    assert _color_mismatches({"cortex_widget_canvas": "#12100F"}, {"cortex_widget_canvas": "#FFFFFF"})

    background = _res("drawable/cortex_widget_background.xml")
    assert "android:shape=\"rectangle\"" in background
    for reference in (
        "@color/cortex_widget_surface",
        "@color/cortex_widget_outline",
        "@dimen/cortex_widget_radius_lg",
    ):
        assert reference in background, f"background does not use {reference}"
    assert not re.search(r"#[0-9A-Fa-f]{6,8}", background)


def _dart_mascot_mappings() -> dict[str, dict[str, str]]:
    source = _read(LIB / "design" / "mascot.dart")
    semantics_block = source.split("String get semanticsLabel", 1)[1].split("};", 1)[0]
    semantics = dict(re.findall(r"MascotState\.(\w+)\s*=>\s*'([^']+)'", semantics_block))

    asset_block = source.split("String get asset", 1)[1].split("};", 1)[0]
    assets: dict[str, str] = {}
    for first, second, asset in re.findall(
        r"MascotState\.(\w+)(?:\s*\|\|\s*MascotState\.(\w+))?\s*=>\s*'([^']+)'", asset_block
    ):
        assets[first] = asset
        if second:
            assets[second] = asset

    ring_block = source.split("Color ringColor(CortexColors colors)", 1)[1].split("};", 1)[0]
    rings = dict(re.findall(r"MascotState\.(\w+)\s*=>\s*colors\.(\w+)", ring_block))
    return {"semantics": semantics, "assets": assets, "rings": rings}


def _when_resource(source: str, function: str, state: str, kind: str) -> str:
    body = _kotlin_function(source, function)
    pattern = re.compile(
        r'((?:"[^"]+"\s*(?:,\s*"[^"]+")*)|else)\s*->\s*R\.' + kind + r"\.([A-Za-z0-9_]+)"
    )
    fallback: str | None = None
    for match in pattern.finditer(body):
        condition, resource = match.group(1), match.group(2)
        if condition == "else":
            fallback = resource
            continue
        states = re.findall(r'"([^"]+)"', condition)
        if state in states:
            return resource
    assert fallback is not None, f"no else branch in {function}"
    return fallback


def _assert_mascot_mapping() -> None:
    provider = _kotlin("CortexWidgetProvider.kt")
    mappings = _dart_mascot_mappings()
    strings = _strings()
    colors = _colors()
    dark = _dart_colors_dark()

    states = ("idle", "thinking", "acting", "error")
    assert set(mappings["semantics"]) == set(states)
    assert set(mappings["assets"]) == set(states)
    assert set(mappings["rings"]) == set(states)

    for state in states:
        expected_mascot = (
            "cortex_widget_mascot_thinking"
            if "thinking" in mappings["assets"][state]
            else "cortex_widget_mascot"
        )
        assert _when_resource(provider, "mascotFor", state, "drawable") == expected_mascot, (
            f"widget mascot pose for {state}"
        )
        assert _when_resource(provider, "ringFor", state, "drawable") == (
            f"cortex_widget_ring_{state}"
        ), f"widget ring drawable for {state}"
        assert _when_resource(provider, "semanticsFor", state, "string") == (
            f"widget_semantics_{state}"
        )
        assert strings[f"widget_semantics_{state}"] == mappings["semantics"][state]

        ring_xml = _res(f"drawable/cortex_widget_ring_{state}.xml")
        assert 'android:shape="oval"' in ring_xml
        assert "@dimen/cortex_widget_hairline" in ring_xml
        assert not re.search(r"#[0-9A-Fa-f]{6,8}", ring_xml), (
            f"ring {state} carries a raw colour"
        )
        color_name = re.search(r"@color/([A-Za-z0-9_]+)", ring_xml)
        assert color_name is not None, f"ring {state} references no colour token"
        role = mappings["rings"][state]
        assert colors[color_name.group(1)] == dark[role], (
            f"ring {state} colour does not mirror CortexColors.dark.{role}"
        )
        assert color_name.group(1) == f"cortex_widget_{_snake(role)}"


def _assert_png_assets() -> None:
    sources = {
        "cortex_widget_mascot.png": "assets/cortex-mascot.png",
        "cortex_widget_mascot_thinking.png": "assets/cortex-mascot-thinking.png",
    }
    for name, source_name in sources.items():
        path = RES / "drawable-nodpi" / name
        assert path.is_file(), f"{name} does not ship"
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{name} is not a PNG"
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        assert max(width, height) == 256, f"{name} long edge is {max(width, height)}, not 256"
        source_path = MOBILE / source_name
        assert source_path.is_file(), f"{source_name} does not exist"
        source_data = source_path.read_bytes()
        source_width = int.from_bytes(source_data[16:20], "big")
        source_height = int.from_bytes(source_data[20:24], "big")
        assert abs(width / height - source_width / source_height) < 0.02, (
            f"{name} does not preserve its aspect ratio"
        )


def _assert_strings() -> None:
    strings = _strings()
    expected = {
        "shortcut_new_chat": "New chat",
        "shortcut_goals": "Goals",
        "shortcut_status": "Status",
        "widget_status_not_paired": "Not paired",
        "widget_status_not_checked": "Not checked",
        "widget_status_checking": "Checking…",
        "widget_status_not_checked_hint": "tap ↻ to check",
        "widget_status_healthy": "healthy",
        "widget_status_unhealthy": "unhealthy",
        "widget_status_offline": "offline",
        "widget_refresh_description": "Refresh health",
        "widget_secondary_format": "v%1$s · %2$s",
        "widget_time_format": "HH:mm",
        "widget_content_description": "%1$s · %2$s",
    }
    for name, value in expected.items():
        assert strings.get(name) == value, f"{name}: expected {value!r}, got {strings.get(name)!r}"
    assert strings.get("widget_description", ""), "widget_description is empty"


def _payload_keys(source: str, method: str) -> list[str]:
    match = re.search(
        rf"static Map<String, Object\?>\s+{re.escape(method)}\([^)]*\)\s*=>([\s\S]*?);",
        source,
    )
    assert match is not None, f"WidgetWire.{method} not found"
    return re.findall(r"'(\w+)'\s*:", match.group(1))


def _assert_token_boundary() -> None:
    widget_bridge = _read(LIB / "src" / "platform" / "widget_bridge.dart")
    assert _payload_keys(widget_bridge, "pairing") == ["baseUrl"]
    assert _payload_keys(widget_bridge, "mascot") == ["state"]
    assert _payload_keys(widget_bridge, "health") == ["status", "version", "at"]
    assert not re.search(r"\bPairing\b", widget_bridge), (
        "the bridge carries the base URL, never a Pairing object"
    )
    assert "pairing_store" not in widget_bridge

    dart_widget_path = {path: _read(MOBILE / path) for path in WIDGET_DART_FILES}
    offenders = _token_offenders(dart_widget_path)
    assert not offenders, "\n".join(offenders)
    assert ".token" not in dart_widget_path["lib/src/state/widget_presence.dart"]

    kotlin_offenders = _token_offenders(_kotlin_sources())
    assert not kotlin_offenders, "\n".join(kotlin_offenders)

    resource_sources = {
        **_xml_sources(),
        "AndroidManifest.xml": _read(ANDROID_MAIN / "AndroidManifest.xml"),
    }
    resource_offenders = _token_offenders(resource_sources)
    assert not resource_offenders, "\n".join(resource_offenders)

    # The scanner can fail.
    assert _token_offenders({"probe.kt": 'val token = "x"'})
    assert _token_offenders({"probe.kt": 'header("Authorization")'})
    assert _token_offenders({"probe.kt": "FlutterSecureStorage()"})


def _assert_snapshot_store() -> None:
    snapshot = _kotlin("WidgetSnapshot.kt")
    assert 'const val PREFS_NAME = "cortex_widget"' in snapshot
    assert 'const val KEY_BASE_URL = "base_url"' in snapshot
    assert 'const val KEY_MASCOT_STATE = "mascot_state"' in snapshot
    assert 'const val PREFIX_APP_HEALTH = "app_health_"' in snapshot
    assert 'const val PREFIX_WIDGET_HEALTH = "widget_health_"' in snapshot
    assert 'const val KEY_WIDGET_HEALTH_STATUS = PREFIX_WIDGET_HEALTH + "status"' in snapshot
    assert 'const val KEY_WIDGET_HEALTH_VERSION = PREFIX_WIDGET_HEALTH + "version"' in snapshot
    assert 'const val KEY_WIDGET_HEALTH_CHECKED_AT = PREFIX_WIDGET_HEALTH + "checked_at"' in snapshot
    assert 'setOf("idle", "thinking", "acting", "error")' in snapshot
    assert "fun fromWire(" in snapshot
    assert "private val LOCK = Any()" in snapshot
    assert "@Synchronized" not in snapshot

    # One shared companion lock covers every snapshot operation across instances.
    for name in (
        "setBaseUrl",
        "setMascotState",
        "setAppHealth",
        "setWidgetHealth",
        "clearServerState",
        "read",
    ):
        body = _kotlin_function(snapshot, name)
        assert "synchronized(LOCK)" in body, f"{name} does not hold the shared store lock"

    write_health = _kotlin_function(snapshot, "writeHealth")
    assert _count(write_health, ".edit()") == 1 and _count(write_health, ".commit()") == 1
    assert "KEY_APP_HEALTH" not in write_health and "KEY_WIDGET_HEALTH" not in write_health
    for param in ("statusKey", "versionKey", "checkedAtKey"):
        assert param in write_health, f"writeHealth misses {param}"

    set_base_url = _kotlin_function(snapshot, "setBaseUrl")
    assert "fun setBaseUrl(baseUrl: String)" in snapshot
    assert _count(set_base_url, ".edit()") == 1 and _count(set_base_url, ".commit()") == 1
    assert "baseUrl == null" not in set_base_url and "remove(KEY_BASE_URL)" not in set_base_url
    assert "APP_HEALTH" not in set_base_url and "WIDGET_HEALTH" not in set_base_url

    set_mascot = _kotlin_function(snapshot, "setMascotState")
    assert _count(set_mascot, ".edit()") == 1 and _count(set_mascot, ".commit()") == 1
    assert "MASCOT_STATES" in set_mascot
    assert "return false" in set_mascot
    assert "APP_HEALTH" not in set_mascot and "WIDGET_HEALTH" not in set_mascot

    set_app = _kotlin_function(snapshot, "setAppHealth")
    assert "writeHealth(" in set_app
    for key in ("KEY_APP_HEALTH_STATUS", "KEY_APP_HEALTH_VERSION", "KEY_APP_HEALTH_CHECKED_AT"):
        assert key in set_app, f"setAppHealth misses {key}"
    assert "WIDGET_HEALTH" not in set_app and "widget_health" not in set_app

    set_widget = _kotlin_function(snapshot, "setWidgetHealth")
    assert "writeHealth(" in set_widget
    assert "prefs.getString(KEY_BASE_URL, null)" in set_widget
    assert "if (baseUrl == null) return" in set_widget
    assert set_widget.index("baseUrl == null") < set_widget.index("writeHealth("), (
        "setWidgetHealth writes before checking base_url"
    )
    for key in ("KEY_WIDGET_HEALTH_STATUS", "KEY_WIDGET_HEALTH_VERSION", "KEY_WIDGET_HEALTH_CHECKED_AT"):
        assert key in set_widget, f"setWidgetHealth misses {key}"
    assert "APP_HEALTH" not in set_widget and "app_health" not in set_widget

    clear_server = _kotlin_function(snapshot, "clearServerState")
    assert "synchronized(LOCK)" in clear_server
    assert _count(clear_server, ".edit()") == 1 and _count(clear_server, ".commit()") == 1
    for key in (
        "KEY_BASE_URL",
        "KEY_APP_HEALTH_STATUS",
        "KEY_APP_HEALTH_VERSION",
        "KEY_APP_HEALTH_CHECKED_AT",
        "KEY_WIDGET_HEALTH_STATUS",
        "KEY_WIDGET_HEALTH_VERSION",
        "KEY_WIDGET_HEALTH_CHECKED_AT",
    ):
        assert f"remove({key})" in clear_server, f"clearServerState misses remove({key})"
    assert "KEY_MASCOT_STATE" not in clear_server and "mascot_state" not in clear_server

    read = _kotlin_function(snapshot, "read")
    assert "appHealth" in read and "widgetHealth" in read
    assert "readHealth(PREFIX_APP_HEALTH)" in snapshot
    assert "readHealth(PREFIX_WIDGET_HEALTH)" in snapshot

    channel = _kotlin("WidgetChannel.kt")
    pair = _kotlin_function(channel, "pair")
    assert "snapshot.clearServerState()" in pair
    assert "snapshot.setBaseUrl(baseUrl)" in pair
    assert "CortexWidgetProvider.updateAll(context)" in pair
    mascot = _kotlin_function(channel, "mascot")
    assert "snapshot.setMascotState(state)" in mascot
    health = _kotlin_function(channel, "health")
    assert "snapshot.setAppHealth(" in health
    assert "setWidgetHealth" not in health and "setBaseUrl" not in health

    client = _kotlin("WidgetHealthClient.kt")
    assert "app_health" not in client and "setAppHealth" not in client
    assert "PREFIX_APP_HEALTH" not in client
    refresh = _kotlin_function(_kotlin("CortexWidgetProvider.kt"), "refreshIfPaired")
    assert "setWidgetHealth(" in refresh and "setAppHealth" not in refresh

    dart_sources = _lib_sources()
    for path, source in dart_sources.items():
        assert "widget_health" not in source, f"{path} names the native widget record"
        assert "setWidgetHealth" not in source, f"{path} calls the native-only writer"
    assert "'setHealth'" in widget_bridge_source()

    # The scanner can fail: a record write that mentions the other namespace.
    assert _mixed_record_offenders("val x = prefs.edit().putString(KEY_APP_HEALTH_STATUS, s) // widget_health")
    assert not _mixed_record_offenders(set_app)


def widget_bridge_source() -> str:
    return _read(LIB / "src" / "platform" / "widget_bridge.dart")


def _mixed_record_offenders(body: str) -> list[str]:
    offenders: list[str] = []
    if "APP_HEALTH" in body and ("WIDGET_HEALTH" in body or "widget_health" in body):
        offenders.append("app record write mentions the widget namespace")
    if "WIDGET_HEALTH" in body and ("APP_HEALTH" in body or "app_health" in body):
        offenders.append("widget record write mentions the app namespace")
    return offenders


def _assert_effective_health() -> None:
    snapshot = _kotlin("WidgetSnapshot.kt")
    effective = _kotlin_function(snapshot, "effectiveHealth")
    assert "checkedAt" in effective
    assert "widget.checkedAt >= app.checkedAt" in effective
    assert "return widget" in effective and "return app" in effective
    assert "if (app == null) return widget" in effective
    assert "if (widget == null) return app" in effective
    for banned in (".copy(", "status =", "version =", "checkedAt =", "PREFIX_"):
        assert banned not in effective, f"effectiveHealth mixes fields via {banned!r}"

    provider = _kotlin("CortexWidgetProvider.kt")
    for function in ("statusText", "secondaryText", "statusColor"):
        body = _kotlin_function(provider, function)
        assert "effectiveHealth(state.appHealth, state.widgetHealth)" in body, (
            f"{function} does not render the effective record"
        )
        assert body.count("state.appHealth") == 1, f"{function} reads state.appHealth directly"
        assert body.count("state.widgetHealth") == 1, f"{function} reads state.widgetHealth directly"
        assert "state.appHealth ?:" not in body

    status = _kotlin_function(provider, "statusText")
    assert "widget_status_not_checked" in status
    secondary = _kotlin_function(provider, "secondaryText")
    assert "health.version" in secondary and "health.checkedAt" in secondary
    assert "widget_secondary_format" in secondary
    assert "formatTime(context, health.checkedAt)" in secondary
    format_time = _kotlin_function(provider, "formatTime")
    assert "widget_time_format" in format_time and "SimpleDateFormat" in format_time
    colour = _kotlin_function(provider, "statusColor")
    assert "HEALTHY -> R.color.cortex_widget_success" in colour.replace("\n", " ")
    assert re.search(r"UNHEALTHY[\s\S]*?OFFLINE\s*->\s*R\.color\.cortex_widget_danger", colour)


def _assert_refresh_contract() -> None:
    client = _kotlin("WidgetHealthClient.kt")
    provider = _kotlin("CortexWidgetProvider.kt")
    info = _read(RES / "xml" / "cortex_widget_info.xml")

    assert '"GET"' in client
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert f'"{method}"' not in client, f"widget client mentions {method}"
    assert "trimEnd('/')" in client and '"/health"' in client
    path_literals = [
        value
        for value in re.findall(r'"([^"]*)"', client)
        if value.startswith("/") or "://" in value
    ]
    assert path_literals == ["/health"], f"widget client calls other paths: {path_literals}"
    assert '"components"' not in client and '"timestamp"' not in client
    assert "CONNECT_TIMEOUT_MS" in client and "READ_TIMEOUT_MS" in client
    assert re.search(r"const val \w*CONNECT_TIMEOUT_MS\w*\s*=\s*10_000", client)
    assert re.search(r"const val \w*READ_TIMEOUT_MS\w*\s*=\s*10_000", client)
    assert len(re.findall(r"\b10_000\b", client)) == 2, "10_000 appears only in the two timeout constants"
    assert "connectTimeout = connectTimeoutMs" in client
    assert "readTimeout = readTimeoutMs" in client
    assert "disconnect()" in client
    assert "while (" not in client
    assert "retry" not in client.lower() and "backoff" not in client.lower()
    assert _count(client, "openConnection()") == 1
    finally_block = client.split("finally {", 1)[1]
    assert "disconnect()" in finally_block

    for source in (client, provider):
        assert "Authorization" not in source and "Bearer" not in source
        assert "token" not in source.lower()
    assert "Authorization" not in client and "setRequestProperty" not in client

    assert "AtomicBoolean" in provider
    assert "compareAndSet(false, true)" in provider
    assert "singleFlight.get()" in provider
    assert "singleFlight.set(false)" in provider
    assert "goAsync()" in provider
    assert "executor.execute" in provider
    assert "pending.finish()" in provider
    assert "finally" in _kotlin_function(provider, "onReceive")
    assert "newSingleThreadExecutor" in provider
    assert "isDaemon = true" in provider
    assert '@Volatile' in provider and "refreshing: Boolean" in provider
    assert "singleFlight.compareAndSet(false, true)" in _kotlin_function(provider, "refreshIfPaired")

    on_update = _kotlin_function(provider, "onUpdate")
    assert "renderWidgets(" in on_update
    assert "fetch(" not in on_update and "executor" not in on_update
    assert 'android:updatePeriodMillis="0"' in info
    for banned in POLL_BANNED:
        assert banned not in provider, f"widget provider polls via {banned}"
    assert "Timer(" not in provider, "widget provider schedules a timer"
    assert "updatePeriodMillis" in _read(RES / "xml" / "cortex_widget_info.xml")

    # Every failure path stores offline: non-2xx and parse failures.
    fetch = _kotlin_function(client, "fetch")
    assert "code in HTTP_SUCCESS_RANGE" in fetch
    assert "offline(System.currentTimeMillis())" in fetch
    parse = _kotlin_function(client, "parseHealth")
    assert "offline(now)" in parse
    assert '"healthy"' in parse and '"unhealthy"' in parse
    offline_start = client.index("fun offline(")
    offline = client[offline_start : offline_start + 300]
    assert "HealthStatus.OFFLINE" in offline and "version = null" in offline


def _assert_health_route() -> None:
    health = _read(ROOT / "src" / "cortex" / "api" / "routes" / "health.py")
    main = _read(ROOT / "src" / "cortex" / "api" / "main.py")
    schemas = _read(ROOT / "src" / "cortex" / "api" / "schemas.py")
    assert '@router.get(' in health
    assert 'APIRouter(prefix="/health"' in health
    for banned in ("get_api_key", "Authorization", "HTTPBearer", "Security("):
        assert banned not in health, f"health route references {banned}"
    mount = main.index("include_router(health_router)")
    protected = main.index("# Protected routes")
    assert mount < protected, "health_router is mounted after the protected routes"
    start = schemas.index("class HealthResponse")
    block = schemas[start : start + 400]
    for field in ("status:", "components:", "version:", "timestamp:"):
        assert field in block, f"HealthResponse misses {field}"
    assert "Literal[\"healthy\", \"unhealthy\"]" in block
    # No server route, schema or migration change mentions the widget.
    for directory in (ROOT / "src" / "cortex", ROOT / "migrations"):
        for path in directory.rglob("*.py"):
            assert "widget" not in path.read_text(encoding="utf-8").lower(), (
                f"{path} mentions the widget; the feature adds no server change"
            )
    assert "cortex_widget" not in _read(ROOT / "src" / "cortex" / "api" / "schemas.py")


def _assert_launch_routing() -> None:
    shortcuts = _read(RES / "xml" / "shortcuts.xml")
    tabs = _read(LIB / "src" / "state" / "tabs.dart")
    controller = _read(LIB / "src" / "state" / "launch_controller.dart")
    intents = _kotlin("LaunchIntents.kt")
    main = _kotlin("MainActivity.kt")
    launch_source = _read(LIB / "src" / "platform" / "launch_source.dart")

    assert "cortex://tab/chat" in shortcuts
    assert "cortex://tab/goals" in shortcuts
    assert "cortex://tab/status" in shortcuts
    for tab in ("chat", "goals", "status"):
        assert f"'cortex://tab/{tab}'" in shortcuts or f'cortex://tab/{tab}"' in shortcuts

    assert "case 'chat' => HomeTab.chat" not in tabs  # Dart uses switch expressions.
    for tab in ("chat", "goals", "status"):
        assert f"'{tab}' => HomeTab.{tab}" in tabs, f"tabs.dart misses {tab}"
    assert "_ => null" in tabs
    assert "HomeTab? homeTabFromShortcutId(String? id)" in tabs
    assert "HomeTab build() => HomeTab.chat" in tabs

    assert 'const val SCHEME = "cortex"' in intents
    assert 'const val HOST_TAB = "tab"' in intents
    assert 'setOf("chat", "goals", "status")' in intents
    assert "if (data.scheme != SCHEME || data.host != HOST_TAB) return null" in intents
    assert "if (segments.size != 1) return null" in intents
    assert "return if (tab in TAB_IDS) tab else null" in intents

    request = _dart_method(controller, "_request")
    assert "homeTabFromShortcutId(id)" in request
    assert "if (tab == null) return" in request
    assert "ref.read(pairingProvider).value != null" in request
    assert "ref.read(tabProvider.notifier).select(tab)" in request
    assert "LaunchState(pending: id)" in request

    on_open = _dart_method(controller, "_onOpenTab")
    assert "_request(id)" in on_open

    # New chat is navigation only: no session POST, no clear, no chat state read.
    for source in (controller, tabs):
        for banned in ("createSession", "chatProvider", "sessionsProvider", ".clear("):
            assert banned not in source, f"{banned} in the launch path is a side effect"
    assert "chat_controller" not in controller and "chat_controller" not in tabs
    assert "SELECT" not in shortcuts.upper()

    # The launch listeners consume and route on the channels the Dart seam uses.
    assert "'cortex/launch'" in launch_source and '"cortex/launch"' in main
    assert "invokeMethod<String>('initialTab')" in launch_source
    assert "call.method != 'openTab'" in launch_source
    assert "MissingPluginException" in launch_source and "PlatformException" in launch_source
    assert '"initialTab" ->' in main
    assert 'channel.invokeMethod("openTab", tab)' in main

    # The scanner can fail: a bare side-effect call is caught.
    assert any(banned in "void _request(String id) { createSession(); }" for banned in ("createSession",))


def _assert_initial_and_pending() -> None:
    main = _kotlin("MainActivity.kt")
    controller = _read(LIB / "src" / "state" / "launch_controller.dart")
    launch_source = _read(LIB / "src" / "platform" / "launch_source.dart")
    app = _read(LIB / "app.dart")
    manifest = _read(ANDROID_MAIN / "AndroidManifest.xml")

    configure = _kotlin_function(main, "configureFlutterEngine")
    assert "pendingTab = LaunchIntents.tabIdFrom(intent)" in configure
    assert "launchChannel = channel" in configure
    assert re.search(r'"initialTab" -> \{[\s\S]*?result\.success\(pendingTab\)[\s\S]*?pendingTab = null', configure), (
        "initialTab must be answered once and cleared"
    )

    on_new_intent = _kotlin_function(main, "onNewIntent")
    assert "setIntent(intent)" in on_new_intent
    assert "LaunchIntents.tabIdFrom(intent) ?: return" in on_new_intent
    assert "pendingTab = tab" in on_new_intent
    assert 'channel.invokeMethod("openTab", tab)' in on_new_intent

    build = _dart_method(controller, "build")
    assert "source.setTabHandler(_onOpenTab)" in build
    assert "ref.onDispose(() => source.setTabHandler(null))" in build
    assert "ref.listen(pairingProvider" in build
    assert "if (next.value != null) _applyPending()" in build
    assert "unawaited(Future<void>.microtask(_consumeInitialTab))" in build

    consume = _dart_method(controller, "_consumeInitialTab")
    assert consume.count("initialTab()") == 1, "initialTab is asked once"
    assert "if (!ref.mounted) return" in consume
    assert "_request(id)" in consume

    apply_pending = _dart_method(controller, "_applyPending")
    assert "final pending = state.pending" in apply_pending
    assert "if (pending == null) return" in apply_pending
    assert apply_pending.index("state = const LaunchState()") < apply_pending.index(
        "select(tab)"
    ), "the pending tab must be cleared before it is applied"
    assert "if (tab != null)" in apply_pending
    assert apply_pending.count("select(tab)") == 1, "the pending tab is applied once"

    assert "Future<String?> initialTab()" in launch_source
    handler = launch_source.split("void setTabHandler", 1)[1]
    assert "if (call.method != 'openTab') return null" in handler
    assert "if (arguments is! String) return null" in handler
    assert "channel.setMethodCallHandler(null)" in handler

    assert 'android:launchMode="singleTop"' in manifest
    assert "if (pairing.value == null)" in app
    assert "home = const PairingScreen();" in app
    assert "home = const HomeShell();" in app
    assert "ref.watch(launchControllerProvider);" in app


def _assert_publisher() -> None:
    presence = _read(LIB / "src" / "state" / "widget_presence.dart")
    presence_mapping = _read(LIB / "src" / "state" / "presence.dart")
    mascot_ui = _read(LIB / "src" / "ui" / "presence_mascot.dart")
    providers = _read(LIB / "src" / "state" / "providers.dart")
    app = _read(LIB / "app.dart")
    bridge = _read(LIB / "src" / "platform" / "widget_bridge.dart")

    assert "fireImmediately: true" in presence
    assert "pairingProvider" in presence and "chatProvider" in presence and "healthProvider" in presence
    assert "_bridge.setPairing(baseUrl)" in presence
    assert "_bridge.setMascotState(state)" in presence
    assert "_bridge.setHealth(" in presence

    publish_pairing = _dart_method(presence, "_publishPairing")
    assert "final baseUrl = pairing.value?.baseUrl" in publish_pairing
    assert "_bridge.setPairing(baseUrl)" in publish_pairing
    assert "if (baseUrl == null)" in publish_pairing
    closing = publish_pairing.split("if (baseUrl == null)", 1)[1].split("else", 1)[0]
    assert "_healthSubscription?.close()" in closing
    assert "_publishHealth" not in closing, "unpair must not push a health record"
    assert "_ref.listen<AsyncValue<Health>>(" in publish_pairing
    assert "healthProvider" in publish_pairing

    publish_mascot = _dart_method(presence, "_publishMascot")
    assert "presenceState(chat)" in publish_mascot
    assert "_bridge.setMascotState(state)" in publish_mascot

    publish_health = _dart_method(presence, "_publishHealth")
    assert "if (health.isLoading) return" in publish_health
    assert "if (health.hasError)" in publish_health
    assert "WidgetHealthStatus.offline" in publish_health
    assert "value.status == 'healthy'" in publish_health
    assert "WidgetHealthStatus.healthy" in publish_health and "WidgetHealthStatus.unhealthy" in publish_health
    assert "version: value.version" in publish_health
    assert "at: DateTime.now()" in publish_health

    assert "ref.watch(widgetPresenceControllerProvider);" in app
    assert "Provider<WidgetBridge> widgetBridgeProvider" in providers
    assert "const SystemWidgetBridge()" in providers
    assert "Provider<LaunchSource> launchSourceProvider" in providers
    assert "const SystemLaunchSource()" in providers

    assert "if (turn == null) return MascotState.idle;" in presence_mapping
    assert "TurnStatus.streaming || TurnStatus.resuming =>" in presence_mapping
    assert "MascotState.acting" in presence_mapping and "MascotState.thinking" in presence_mapping
    assert "TurnStatus.failed || TurnStatus.disconnected => MascotState.error" in presence_mapping
    assert "TurnStatus.awaitingAnswer => MascotState.idle" in presence_mapping
    assert "TurnStatus.complete || TurnStatus.incomplete => MascotState.idle" in presence_mapping
    assert "import '../state/presence.dart';" in mascot_ui
    for path, source in _lib_sources().items():
        if path != "lib/src/state/presence.dart":
            assert "MascotState presenceState(" not in source, f"{path} defines a second presenceState"

    assert "cortex/widget" in bridge
    for method in ("setPairing", "setMascotState", "setHealth"):
        assert f"'{method}'" in bridge or f'"{method}"' in bridge, f"widget bridge misses {method}"
    channel = _kotlin("WidgetChannel.kt")
    for method in ("setPairing", "setMascotState", "setHealth"):
        assert f'"{method}"' in channel, f"WidgetChannel misses {method}"
    assert 'CHANNEL = "cortex/widget"' in channel


def _assert_no_new_dependency() -> None:
    pubspec = yaml.safe_load(_read(MOBILE / "pubspec.yaml"))
    deps = set(pubspec.get("dependencies", {})) - {"flutter"}
    assert deps == EXPECTED_DEPS, f"pubspec dependencies changed: {sorted(deps)}"
    dev = set(pubspec.get("dev_dependencies", {})) - {"flutter_test"}
    assert dev == EXPECTED_DEV_DEPS, f"pubspec dev_dependencies changed: {sorted(dev)}"
    gradle = _read(MOBILE / "android" / "app" / "build.gradle.kts")
    assert _count(gradle, "implementation(") == 0, "build.gradle.kts adds an implementation dependency"
    assert "implementation(" not in gradle


def _assert_mobile_checks() -> None:
    workflow = yaml.safe_load(_read(CI))
    job = workflow["jobs"].get("mobile")
    assert job is not None, ".github/workflows/ci.yml has no mobile job"
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    for command in (
        "flutter pub get",
        "flutter analyze",
        "flutter test",
        "flutter build apk --release",
    ):
        assert command in commands, f"the mobile CI job does not run {command!r}"
    working_directory = job.get("defaults", {}).get("run", {}).get("working-directory")
    assert working_directory == "mobile"


def _assert_design_decisions() -> None:
    design = _read(DESIGN)
    spec = _read(SPEC)
    assert "## Decision — native AppWidgetProvider" in design
    assert "## Decision — separate app and widget health records" in design
    assert "## Decision — shortcuts navigate only" in design
    assert design.count("Owner sign-off**: 2026-12-28") >= 3, "design decisions lack the dated owner sign-off"
    assert "Approva piani, review suggerito (Recommended)" in design
    assert "updatePeriodMillis = 0" in design
    assert "no retry" in design.lower()
    assert "cortex_widget" in design
    assert "FlutterSecureStorage" in design
    assert "## Design answers" in spec and "## Implementation decisions" in spec
    assert "2026-12-28" in spec and "Approva piani, review suggerito (Recommended)" in spec
    assert "### Endpoint contracts" in spec and "### Channel contracts" in spec
    assert "### Data model" in spec and "### System invariants" in spec
    for index in range(1, 11):
        assert f"**D{index} —" in spec, f"spec misses decision D{index}"
    for invariant in range(1, 20):
        assert f"| N-{invariant} |" in spec, f"spec misses invariant N-{invariant}"


def _assert_nfr_pinning(ac_id: str, expected: list[str]) -> None:
    rows = _traceability_rows()
    assert ac_id in rows, f"traceability has no row for {ac_id}"
    row = rows[ac_id]
    assert _nfr_ids(row) == expected, f"{ac_id} NFRs are {_nfr_ids(row)}, not {expected}"
    assert "test_ticket_" in row["tests"]
    invariant_rows = _invariant_rows()
    module_tests = _module_test_names()
    for nfr_id in expected:
        assert nfr_id in invariant_rows, f"System invariants has no row {nfr_id}"
        verified = invariant_rows[nfr_id]["verified"]
        match = re.fullmatch(
            r"`tests/unit/test_mobile_home_widget_contract\.py::(test_\w+)`", verified
        )
        assert match is not None, f"{nfr_id} verified in is {verified!r}"
        assert match.group(1) in module_tests, f"{nfr_id} names missing test {match.group(1)}"
    assert expected[0] in invariant_rows


def _assert_mobile_tests_exist_for(ac_id: str) -> None:
    rows = _traceability_rows()
    assert ac_id in rows, f"traceability has no row for {ac_id}"
    row = rows[ac_id]
    entries = _mobile_test_entries(ac_id, row["mobile"])
    if row["mobile"].strip() == "—":
        assert _nfr_ids(row), f"{ac_id} has no mobile test and no NFR"
        return
    for relative, name in entries:
        path = ROOT / relative
        assert path.is_file(), f"{ac_id}: {relative} does not exist"
        names = _dart_test_names(path.read_text(encoding="utf-8"))
        assert name in names, f"{ac_id}: {relative} has no test named {name!r}"


# ─── Invariants N-1..N-19 ───────────────────────────────────────────────────


def test_invariant_n1_module_map_matches_lib_layout() -> None:
    sources = _lib_sources()
    assert sources, "mobile/lib contains no Dart sources"
    spec = _read(SPEC)
    module_map = spec.split("### Module map", 1)[1].split("```mermaid", 1)[0]
    declared = dict(re.findall(r"\|\s*`([^`]+)`\s*\(`mobile/lib/([^`]+)`\)", module_map))
    assert set(declared) == {"design", "src/api", "src/storage", "src/platform", "src/state", "src/ui"}, (
        f"spec declares Dart areas {sorted(declared)}"
    )
    assert "`app.dart`, `main.dart`" in module_map
    for area, relative in declared.items():
        directory = LIB / relative.rstrip("/")
        assert directory.is_dir(), f"declared area {area} has no mobile/lib/{relative}"
        assert any(directory.rglob("*.dart")), f"declared area {area} owns no Dart source"

    actual_dirs = {
        AREA_ROOTS[area]
        for path in sources
        if (area := _area_of(path)) not in (None, "main", "app")
    }
    expected_dirs = {f"lib/{path.rstrip('/')}" for path in declared.values()}
    assert actual_dirs == expected_dirs, (
        f"mobile/lib areas {sorted(actual_dirs)} do not match the map {sorted(expected_dirs)}"
    )
    top_dirs = {path.relative_to(LIB).as_posix() for path in LIB.iterdir() if path.is_dir()}
    src_dirs = {path.relative_to(LIB).as_posix() for path in (LIB / "src").iterdir() if path.is_dir()}
    assert top_dirs == {"design", "src"}, f"undeclared top-level directories under lib/: {sorted(top_dirs)}"
    assert src_dirs == {"src/api", "src/platform", "src/state", "src/storage", "src/ui"}, (
        f"undeclared areas under lib/src/: {sorted(src_dirs)}"
    )
    undeclared = [path for path in sources if _area_of(path) is None]
    assert not undeclared, f"undeclared files under mobile/lib: {undeclared}"
    assert _area_of("lib/app.dart") == "app" and _area_of("lib/main.dart") == "main"
    for area, root in AREA_ROOTS.items():
        assert any(path == root or path.startswith(f"{root}/") for path in sources), (
            f"declared area {area} owns no source"
        )
    # A new top-level area is caught by the same rule.
    assert _area_of("lib/extra/thing.dart") is None


def test_invariant_n2_only_allowed_area_edges() -> None:
    sources = _lib_sources()
    offenders = _disallowed_edges(sources)
    assert not offenders, "\n".join(offenders)
    channels = _channel_offenders(sources)
    assert not channels, f"MethodChannel outside lib/src/platform/: {channels}"
    for path in (
        "lib/src/platform/haptics.dart",
        "lib/src/platform/launch_source.dart",
        "lib/src/platform/widget_bridge.dart",
    ):
        assert path in sources, f"{path} must exist as the native seam"
        assert "MethodChannel(" in sources[path], f"{path} owns a MethodChannel"
        assert "MissingPluginException" in sources[path] and "PlatformException" in sources[path]
    assert "MethodChannel('cortex/haptics')" in sources["lib/src/platform/haptics.dart"]
    assert "MethodChannel('cortex/launch')" in sources["lib/src/platform/launch_source.dart"]
    assert "MethodChannel('cortex/widget')" in sources["lib/src/platform/widget_bridge.dart"]
    # The scanner can fail on a disallowed edge and on a channel in a module.
    assert _disallowed_edges(
        {"lib/src/state/offender.dart": "import '../ui/home_shell.dart';\n"}
    )
    assert _disallowed_edges(
        {"lib/src/state/offender.dart": "import 'package:cortex_mobile/src/ui/home_shell.dart';\n"}
    )
    assert _channel_offenders({"lib/src/ui/bad.dart": "const c = MethodChannel('x');\n"})


def test_invariant_n3_cortex_widget_owned_by_native_widget() -> None:
    dart_sources = _lib_sources()
    kotlin_sources = _kotlin_sources()
    assert set(kotlin_sources) == set(KOTLIN_FILES)

    assert _kotlin_prefs_owners(kotlin_sources) == ["WidgetSnapshot.kt"], (
        f"cortex_widget owners: {_kotlin_prefs_owners(kotlin_sources)}"
    )
    for name, source in kotlin_sources.items():
        assert _kotlin_prefs_owners({"probe.kt": source}) or name != "WidgetSnapshot.kt"
        for needle in ("FlutterSecureStorage", "FlutterSharedPreferences", "cortex.base_url", "cortex.token"):
            assert needle not in source, f"{name} touches Dart storage {needle}"

    offenders = _dart_store_offenders(dart_sources)
    assert not offenders, "\n".join(offenders)
    pairing_store = dart_sources["lib/src/storage/pairing_store.dart"]
    assert "cortex.base_url" in pairing_store and "cortex.token" in pairing_store
    assert "FlutterSecureStorage" in pairing_store

    # The scanner can fail.
    assert _dart_store_offenders(
        {"lib/src/state/probe.dart": "prefs.getString('cortex_widget')"}
    )
    assert _kotlin_prefs_owners({"Probe.kt": 'context.getSharedPreferences("cortex_widget", 0)'})


def test_invariant_n4_acyclic_area_dependencies() -> None:
    sources = _lib_sources()
    graph = _area_graph(sources)
    cycle = _find_cycle(graph)
    assert cycle is None, f"import cycle: {' -> '.join(cycle or [])}"
    for from_area, to_areas in graph.items():
        extra = to_areas - ALLOWED_EDGES[from_area]
        assert not extra, f"undeclared edges from {from_area}: {sorted(extra)}"
    assert not _disallowed_edges(sources)
    # Key downward edges the feature relies on exist.
    assert "design" in graph["platform"]
    assert {"api", "platform", "storage", "design"} <= graph["state"]
    assert "state" in graph["ui"]
    assert "ui" in graph["app"]
    assert "app" in graph["main"]
    assert "state" in graph["main"] and "storage" in graph["main"]
    # The scanner can fail: a two-area cycle is reported.
    assert _find_cycle({"state": {"ui"}, "ui": {"state"}}) is not None


def test_invariant_n5_cross_module_channels_only() -> None:
    widget_bridge = _read(LIB / "src" / "platform" / "widget_bridge.dart")
    launch_source = _read(LIB / "src" / "platform" / "launch_source.dart")
    main = _kotlin("MainActivity.kt")
    channel = _kotlin("WidgetChannel.kt")
    intents = _kotlin("LaunchIntents.kt")

    assert "'cortex/widget'" in widget_bridge
    assert 'CHANNEL = "cortex/widget"' in channel
    assert "'cortex/launch'" in launch_source
    assert '"cortex/launch"' in main
    assert "'cortex/haptics'" in _read(LIB / "src" / "platform" / "haptics.dart")
    assert '"cortex/haptics"' in main
    for method in ("setPairing", "setMascotState", "setHealth"):
        assert f"'{method}'" in widget_bridge and f'"{method}"' in channel
    assert "'initialTab'" in launch_source and '"initialTab"' in main
    assert "'openTab'" in launch_source and '"openTab"' in main
    assert "notImplemented()" in channel and "notImplemented()" in main
    assert 'const val SCHEME = "cortex"' in intents

    # Dart never writes native prefs or constructs native store calls.
    dart_sources = _lib_sources()
    for path, source in dart_sources.items():
        for needle in (
            "getSharedPreferences",
            "cortex_widget",
            "setBaseUrl",
            "setAppHealth",
            "setWidgetHealth",
            "clearServerState",
            "EventChannel",
        ):
            if needle == "EventChannel" and path == "lib/src/platform/voice.dart":
                continue  # voice input/read-aloud owns its own event channels (#253)
            assert needle not in source, f"{path} bypasses the channel via {needle}"
    # Native never opens Dart storage; only the widget module writes the prefs.
    kotlin_sources = _kotlin_sources()
    for name, source in kotlin_sources.items():
        if name != "VoiceBridge.kt":
            assert "EventChannel" not in source
        assert "OnSharedPreferenceChangeListener" not in source
        assert "registerOnSharedPreferenceChangeListener" not in source
        if name != "WidgetSnapshot.kt":
            assert ".edit()" not in source, f"{name} writes the widget preferences directly"
            assert "getSharedPreferences" not in source
    assert "WidgetSnapshot(context).read()" in _kotlin("CortexWidgetProvider.kt")
    assert "val snapshot = WidgetSnapshot(appContext)" in main or "WidgetSnapshot(" in channel
    assert "snapshot.setBaseUrl(baseUrl)" in channel
    assert "snapshot.setMascotState(state)" in channel
    assert "snapshot.setAppHealth(" in channel
    assert "snapshot.setWidgetHealth(result)" in _kotlin("CortexWidgetProvider.kt")


def test_invariant_n6_design_imports_no_module() -> None:
    sources = _lib_sources()
    design_sources = {path: source for path, source in sources.items() if path.startswith("lib/design/")}
    assert design_sources, "lib/design owns no sources"
    for path, source in design_sources.items():
        for specifier in _imports_of(source):
            if specifier.startswith("dart:") or specifier.startswith("package:flutter/"):
                continue
            assert not specifier.startswith("package:"), f"{path} imports a non-Flutter package {specifier}"
            target = _resolve_import(path, specifier)
            assert target is not None and target.startswith("lib/design/"), (
                f"{path} imports outside the shared kernel: {specifier}"
            )
            assert not target.startswith("lib/src/"), f"{path} imports module {specifier}"
    for path in (
        "lib/design/tokens.dart",
        "lib/design/mascot.dart",
        "lib/design/theme.dart",
        "lib/design/components.dart",
    ):
        assert path in design_sources
    # The scanner can fail.
    assert _resolve_import("lib/design/bad.dart", "../src/state/tabs.dart") == "lib/src/state/tabs.dart"


def test_invariant_n7_feature_tests_inject_platform_seams() -> None:
    feature_files = (
        "widget_controller_test.dart",
        "widget_boundary_test.dart",
        "widget_resources_test.dart",
    )
    for name in feature_files:
        source = _read(MOBILE / "test" / name)
        found = _forbidden_feature_tokens(source)
        assert not found, f"{name} constructs a real seam: {found}"

    controller = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "class FakeLaunchSource implements LaunchSource" in controller
    assert "class FakeWidgetBridge implements WidgetBridge" in controller
    for override in (
        "pairingStoreProvider.overrideWithValue",
        "cortexApiProvider.overrideWithValue",
        "launchSourceProvider.overrideWithValue",
        "widgetBridgeProvider.overrideWithValue",
    ):
        assert override in controller, f"feature test misses {override}"
    assert "MemoryPairingStore" in controller and "FakeCortexApi" in controller

    boundaries = _read(MOBILE / "test" / "architecture_boundaries_test.dart")
    for name in feature_files:
        assert f"test/{name}" in boundaries, f"guard does not scan test/{name}"
    for token in FORBIDDEN_FEATURE_TEST_TOKENS:
        assert f"'{token}'" in boundaries, f"guard does not forbid {token}"
    assert "the scanner can fail" in boundaries
    assert "forbiddenTokensIn" in boundaries and "featureTestOffenders" in boundaries

    # The scanner can fail on a feature test building the real seam.
    assert _forbidden_feature_tokens("const source = SystemLaunchSource();") == ["SystemLaunchSource("]
    assert _forbidden_feature_tokens("const c = MethodChannel('cortex/launch');") == ["MethodChannel("]


def test_invariant_n8_no_token_in_widget_snapshot() -> None:
    _assert_token_boundary()
    # The token boundary covers the Dart widget path, all Kotlin, XML and manifest.
    for name in WIDGET_DART_FILES:
        assert "token" not in _read(MOBILE / name).lower(), f"{name} mentions token"
    for name, source in _kotlin_sources().items():
        assert "Authorization" not in source and "Bearer" not in source, name
        assert "token" not in source.lower(), f"{name} mentions token"
    for name, source in _xml_sources().items():
        assert "token" not in source.lower(), f"{name} mentions token"
    assert "token" not in _read(ANDROID_MAIN / "AndroidManifest.xml").lower()


def test_invariant_n9_snapshot_keys_are_disjoint_by_writer() -> None:
    _assert_snapshot_store()


def test_invariant_n10_effective_health_is_latest_whole_record() -> None:
    _assert_effective_health()


def test_invariant_n11_pairing_gates_the_widget() -> None:
    provider = _kotlin("CortexWidgetProvider.kt")
    refresh = _kotlin_function(provider, "refreshIfPaired")
    assert "baseUrl == null" in refresh
    assert refresh.index("baseUrl == null") < refresh.index("fetch("), (
        "the unpaired check must run before any fetch"
    )
    assert "renderWidgets(appContext)" in refresh.split("baseUrl == null", 1)[1].split("fetch(", 1)[0]

    build_views = _kotlin_function(provider, "buildViews")
    assert "if (state.baseUrl != null)" in build_views
    paired_branch = build_views.split("if (state.baseUrl != null)", 1)[1].split("} else {", 1)[0]
    unpaired_branch = build_views.split("} else {", 1)[1]
    assert "View.VISIBLE" in paired_branch
    assert "refreshIntent(context)" in paired_branch
    assert "View.GONE" in unpaired_branch
    assert "refreshIntent(" not in unpaired_branch, "an unpaired widget wires no refresh control"
    assert build_views.index("if (state.baseUrl != null)") < build_views.index("refreshIntent(context)")

    status = _kotlin_function(provider, "statusText")
    assert "if (state.baseUrl == null)" in status
    assert "widget_status_not_paired" in status
    assert status.index("state.baseUrl == null") < status.index("widget_status_checking")
    assert status.index("widget_status_not_paired") < status.index("effectiveHealth(")
    secondary = _kotlin_function(provider, "secondaryText")
    assert "if (state.baseUrl == null) return \"\"" in secondary
    colour = _kotlin_function(provider, "statusColor")
    assert "state.baseUrl == null" in colour

    snapshot = _kotlin("WidgetSnapshot.kt")
    clear_server = _kotlin_function(snapshot, "clearServerState")
    assert "remove(KEY_BASE_URL)" in clear_server
    for key in (
        "KEY_APP_HEALTH_STATUS",
        "KEY_APP_HEALTH_VERSION",
        "KEY_APP_HEALTH_CHECKED_AT",
        "KEY_WIDGET_HEALTH_STATUS",
        "KEY_WIDGET_HEALTH_VERSION",
        "KEY_WIDGET_HEALTH_CHECKED_AT",
    ):
        assert f"remove({key})" in clear_server
    assert "KEY_MASCOT_STATE" not in clear_server
    channel = _kotlin("WidgetChannel.kt")
    pair = _kotlin_function(channel, "pair")
    assert "null -> snapshot.clearServerState()" in pair
    assert "is String" in pair and "snapshot.setBaseUrl(baseUrl)" in pair
    assert "CortexWidgetProvider.updateAll(context)" in pair

    presence = _read(LIB / "src" / "state" / "widget_presence.dart")
    publish_pairing = _dart_method(presence, "_publishPairing")
    assert "_bridge.setPairing(baseUrl)" in publish_pairing
    assert "_healthSubscription?.close()" in publish_pairing


def test_invariant_n12_widget_refresh_is_bounded_single_flight_and_unauthenticated() -> None:
    _assert_refresh_contract()


def test_invariant_n13_health_route_is_unauthenticated() -> None:
    _assert_health_route()


def test_invariant_n14_every_widget_state_has_label_and_colour() -> None:
    strings = _strings()
    labels = {
        "widget_status_not_paired": "Not paired",
        "widget_status_not_checked": "Not checked",
        "widget_status_checking": "Checking…",
        "widget_status_healthy": "healthy",
        "widget_status_unhealthy": "unhealthy",
        "widget_status_offline": "offline",
    }
    for key, value in labels.items():
        assert strings.get(key) == value, f"label {key} is {strings.get(key)!r}"
    assert "widget_refresh_description" in strings
    colors = _colors()
    for token in ("cortex_widget_success", "cortex_widget_danger", "cortex_widget_text_muted"):
        assert token in colors, f"{token} colour token missing"

    provider = _kotlin("CortexWidgetProvider.kt")
    status = _kotlin_function(provider, "statusText")
    for key in labels:
        assert key in status, f"statusText does not render {key}"
    assert status.index("widget_status_not_paired") < status.index("widget_status_checking")
    colour = _kotlin_function(provider, "statusColor")
    assert "refreshing" in colour and "state.baseUrl == null" in colour
    assert re.search(r"HEALTHY\s*->\s*R\.color\.cortex_widget_success", colour)
    assert re.search(r"UNHEALTHY[\s\S]*?OFFLINE\s*->\s*R\.color\.cortex_widget_danger", colour)
    assert _count(colour, "cortex_widget_text_muted") >= 2

    build_views = _kotlin_function(provider, "buildViews")
    for needle in (
        "cortex_widget_refresh",
        "refreshIntent(context)",
        "View.VISIBLE",
        "View.GONE",
        "refreshing",
        "cortex_widget_root",
        "bodyIntent(context)",
        "setContentDescription",
    ):
        assert needle in build_views, f"buildViews misses {needle}"
    assert "statusText(context, state, checking)" in build_views
    assert "statusColor(state, checking)" in build_views
    assert "secondaryText(context, state)" in build_views
    assert "effectiveHealth(state.appHealth, state.widgetHealth)" in provider
    assert "R.string.widget_content_description" in build_views
    assert "semanticsFor(context, state.mascotState)" in build_views

    refresh = _kotlin_function(provider, "refreshIfPaired")
    assert "refreshing = true" in refresh
    assert refresh.index("refreshing = true") < refresh.index("fetch(")
    finally_body = refresh.split("finally {", 1)[1]
    assert "refreshing = false" in finally_body
    assert "renderWidgets(appContext)" in finally_body
    assert "singleFlight.set(false)" in finally_body

    _assert_touch_target()
    _assert_layout()


def test_invariant_n15_widget_tokens_match_dart_tokens() -> None:
    _assert_tokens_match_dart()
    _assert_mascot_mapping()
    assert not _color_mismatches(
        {"cortex_widget_canvas": "#12100F", "cortex_widget_accent": "#E0867B"},
        _colors(),
    )
    assert _color_mismatches(
        {"cortex_widget_canvas": "#12100F"}, {"cortex_widget_canvas": "#000000"}
    )


def test_invariant_n16_launch_routes_every_shortcut_to_its_tab() -> None:
    _assert_shortcuts()
    _assert_manifest()
    _assert_launch_routing()
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "new_chat_never_creates_a_session_or_clears_the_conversation" in controller_test
    assert "expect(api.createSessionCalls, 0" in controller_test
    assert "identical(after, before)" in controller_test


def test_invariant_n17_unpaired_launch_waits_then_lands_on_requested_tab() -> None:
    _assert_initial_and_pending()
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    for name in (
        "unpaired_launch_waits_then_lands_on_requested_tab",
        "unpaired_cold_shortcut_waits_then_lands_on_requested_tab",
        "warm_open_tab_switches_tab_in_place",
    ):
        assert name in controller_test, f"widget_controller_test misses {name}"
    assert "expect(app.launchState.pending, 'goals')" in controller_test
    assert "expect(app.launchState.pending, 'status')" in controller_test


def test_invariant_n18_publisher_syncs_pairing_mascot_and_health() -> None:
    _assert_publisher()
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "publisher_syncs_pairing_mascot_and_health" in controller_test
    assert "unpaired_start_publishes_no_health_record" in controller_test


def test_invariant_n19_widget_assets_and_touch_target() -> None:
    _assert_png_assets()
    _assert_touch_target()
    _assert_shortcuts()
    _assert_manifest()
    assert sorted(path.name for path in (RES / "drawable-nodpi").glob("*.png")) == [
        "cortex_widget_mascot.png",
        "cortex_widget_mascot_thinking.png",
    ]


# ─── Acceptance criteria AC-1..AC-17 ─────────────────────────────────────────


@pytest.mark.parametrize("ac_id", [f"AC-{number}" for number in range(1, 18)])
def test_the_acceptance_criterion_names_a_mobile_test_that_exists(ac_id: str) -> None:
    """Every Dart test the spec names for *ac_id* exists, and CI runs the suite."""
    _assert_mobile_tests_exist_for(ac_id)
    workflow = yaml.safe_load(_read(CI))
    mobile_job = workflow["jobs"].get("mobile")
    assert mobile_job is not None, ".github/workflows/ci.yml has no `mobile` job"
    commands = "\n".join(step.get("run", "") for step in mobile_job["steps"])
    assert "flutter test" in commands, "the mobile CI job does not run `flutter test`"


def test_shortcuts_declare_three_tabs_with_explicit_intents() -> None:
    _assert_shortcuts()
    _assert_manifest()
    strings = _strings()
    for label_key, label, _tab in EXPECTED_SHORTCUTS.values():
        assert strings.get(label_key) == label
    tabs = _read(LIB / "src" / "state" / "tabs.dart")
    for tab in ("chat", "goals", "status"):
        assert f"'{tab}' => HomeTab.{tab}" in tabs
    assert "cortex://tab/" in _read(RES / "xml" / "shortcuts.xml")
    assert "new_chat" in _read(RES / "xml" / "shortcuts.xml")
    # The shortcuts are named in the Dart tests the spec points at.
    _assert_mobile_tests_exist_for("AC-1")


def test_new_chat_is_navigation_only() -> None:
    controller = _read(LIB / "src" / "state" / "launch_controller.dart")
    tabs = _read(LIB / "src" / "state" / "tabs.dart")
    assert "'chat' => HomeTab.chat" in tabs
    for source in (controller, tabs):
        assert "createSession" not in source
        assert ".clear(" not in source
        assert "chatProvider" not in source
    request = _dart_method(controller, "_request")
    assert "ref.read(tabProvider.notifier).select(tab)" in request
    assert "chat" not in request
    shortcuts = _read(RES / "xml" / "shortcuts.xml")
    assert 'android:shortcutId="new_chat"' in shortcuts
    assert 'android:data="cortex://tab/chat"' in shortcuts
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "new_chat_never_creates_a_session_or_clears_the_conversation" in controller_test
    assert "createSessionCalls, 1" in controller_test
    assert "identical(after, before)" in controller_test


def test_unpaired_start_holds_pending_tab() -> None:
    _assert_initial_and_pending()
    controller = _read(LIB / "src" / "state" / "launch_controller.dart")
    request = _dart_method(controller, "_request")
    assert "LaunchState(pending: id)" in request
    apply_pending = _dart_method(controller, "_applyPending")
    assert apply_pending.index("state = const LaunchState()") < apply_pending.index("select(tab)")
    assert "if (pending == null) return" in apply_pending
    app = _read(LIB / "app.dart")
    assert "home = const PairingScreen();" in app and "home = const HomeShell();" in app
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "unpaired_launch_waits_then_lands_on_requested_tab" in controller_test
    assert "unpaired_cold_shortcut_waits_then_lands_on_requested_tab" in controller_test


def test_mobile_checks_and_no_new_dependency() -> None:
    _assert_mobile_checks()
    _assert_no_new_dependency()
    _assert_shortcuts()
    _assert_strings()
    _assert_design_decisions()
    _assert_mobile_tests_exist_for("AC-4")
    shortcuts = _read(RES / "xml" / "shortcuts.xml")
    assert "@mipmap/ic_launcher" in shortcuts
    assert "shortcutShortLabel" in shortcuts and "shortcutLongLabel" in shortcuts


def test_module_guard_and_control_scanner() -> None:
    guard = _read(MOBILE / "test" / "architecture_boundaries_test.dart")
    for name in (
        "module_map_matches_lib_layout",
        "only_allowed_area_edges",
        "no_cyclic_area_imports",
        "design_imports_no_module",
        "feature_tests_inject_platform_seams",
        "the scanner can fail",
    ):
        assert f"test('{name}'" in guard, f"architecture_boundaries_test misses {name}"
    for helper in (
        "disallowedEdges",
        "areaGraph",
        "findCycle",
        "importsOutsideArea",
        "channelOffenders",
        "forbiddenTokensIn",
        "featureTestOffenders",
    ):
        assert f"{helper}(" in guard, f"guard misses {helper}"
    # The guard runs the same control-violation checks it claims to.
    assert "expect(disallowedEdges(stateToUi), isNotEmpty);" in guard
    assert "findCycle(" in guard and "isNotNull" in guard
    assert "expect(importsOutsideArea(designToState, 'design'), isNotEmpty);" in guard
    assert "expect(areaOf('lib/extra/thing.dart'), isNull);" in guard
    assert "expect(channelOffenders(channelOutside), isNotEmpty);" in guard
    assert "forbiddenTokensIn('const source = SystemLaunchSource();')" in guard
    assert "featureTestFiles" in guard
    # The guard's declarations match the real layout and stay green.
    sources = _lib_sources()
    assert not _disallowed_edges(sources)
    assert _find_cycle(_area_graph(sources)) is None
    assert not _channel_offenders(sources)
    for area, root in AREA_ROOTS.items():
        assert f"'{area}': '{root}'" in guard, f"guard areaRoots misses {area} -> {root}"
    # Control violations are caught by this test's own scanner too.
    assert _disallowed_edges({"lib/src/state/x.dart": "import '../ui/y.dart';"})
    assert _find_cycle({"state": {"ui"}, "ui": {"state"}})
    assert _channel_offenders({"lib/src/ui/x.dart": "MethodChannel('x')"})
    assert _forbidden_feature_tokens("SystemWidgetBridge()")
    _assert_mobile_tests_exist_for("AC-5")


def test_ticket_263_invariants_are_pinned() -> None:
    _assert_nfr_pinning("AC-6", ["N-1", "N-2", "N-4", "N-6", "N-7", "N-16", "N-17"])
    rows = _traceability_rows()
    assert "test_ticket_263_invariants_are_pinned" in rows["AC-6"]["tests"]
    invariant_rows = _invariant_rows()
    assert set(invariant_rows) == {f"N-{number}" for number in range(1, 20)}
    for nfr_id in ("N-1", "N-2", "N-4", "N-6", "N-7", "N-16", "N-17"):
        assert invariant_rows[nfr_id]["law"] and invariant_rows[nfr_id]["negation"]


def test_widget_render_states_cover_presence_and_health() -> None:
    _assert_strings()
    _assert_tokens_match_dart()
    _assert_mascot_mapping()
    _assert_publisher()
    provider = _kotlin("CortexWidgetProvider.kt")
    for function in ("statusText", "secondaryText", "statusColor", "mascotFor", "ringFor", "semanticsFor", "buildViews"):
        assert _kotlin_function(provider, function)
    _assert_mobile_tests_exist_for("AC-7")


def test_widget_body_tap_opens_app_without_forcing_a_tab() -> None:
    provider = _kotlin("CortexWidgetProvider.kt")
    body = _kotlin_function(provider, "bodyIntent")
    assert "Intent.ACTION_MAIN" in body
    assert "Intent.CATEGORY_LAUNCHER" in body
    assert "MainActivity::class.java" in body
    assert "PendingIntent.getActivity" in body
    assert "ACTION_REFRESH" not in body
    assert "cortex://" not in body and "setData" not in body and "putExtra" not in body
    assert "CATEGORY_LAUNCHER" in body and "FLAG_IMMUTABLE" in body
    assert "cortex/launch" not in body and "openTab" not in body

    refresh = _kotlin_function(provider, "refreshIntent")
    assert "setClass(" in refresh and "CortexWidgetProvider::class.java" in refresh
    assert "setAction(ACTION_REFRESH)" in refresh
    assert "PendingIntent.getBroadcast" in refresh
    assert "FLAG_UPDATE_CURRENT" in refresh and "FLAG_IMMUTABLE" in refresh
    assert 'const val ACTION_REFRESH = "com.cortex.cortex_mobile.action.REFRESH_WIDGET"' in provider

    build_views = _kotlin_function(provider, "buildViews")
    assert "views.setOnClickPendingIntent(R.id.cortex_widget_root, bodyIntent(context))" in build_views
    assert "views.setOnClickPendingIntent(" in build_views and "refreshIntent(context)" in build_views
    assert 'android:updatePeriodMillis="0"' in _read(RES / "xml" / "cortex_widget_info.xml")
    _assert_widget_info()
    _assert_mobile_tests_exist_for("AC-8")


def test_no_token_reaches_widget_and_unpair_clears() -> None:
    _assert_token_boundary()
    _assert_snapshot_store()
    snapshot = _kotlin("WidgetSnapshot.kt")
    clear_server = _kotlin_function(snapshot, "clearServerState")
    assert _count(clear_server, ".edit()") == 1 and _count(clear_server, ".commit()") == 1
    assert "remove(KEY_BASE_URL)" in clear_server
    assert "KEY_MASCOT_STATE" not in clear_server
    channel = _kotlin("WidgetChannel.kt")
    pair = _kotlin_function(channel, "pair")
    assert "null -> snapshot.clearServerState()" in pair
    presence = _read(LIB / "src" / "state" / "widget_presence.dart")
    publish_pairing = _dart_method(presence, "_publishPairing")
    assert "_bridge.setPairing(baseUrl)" in publish_pairing
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "unpair_clears_widget_server_state_without_token" in controller_test
    assert "expect(bridge.pairings.last, isNull" in controller_test
    _assert_mobile_tests_exist_for("AC-9")


def test_guard_tests_and_no_new_dependency() -> None:
    boundary = _read(MOBILE / "test" / "widget_boundary_test.dart")
    resources = _read(MOBILE / "test" / "widget_resources_test.dart")
    assert "test('snapshot_app_health_keys_are_one_whole_record'" in boundary
    assert "test('widget_assets_are_256px_png_copies'" in resources
    assert "test('no_token_in_widget_snapshot'" in boundary
    assert "test('cortex_widget_owned_by_native_widget'" in boundary
    _assert_snapshot_store()
    _assert_png_assets()
    _assert_no_new_dependency()
    _assert_widget_info()
    _assert_mobile_tests_exist_for("AC-10")


def test_ticket_264_invariants_are_pinned() -> None:
    _assert_nfr_pinning("AC-11", ["N-3", "N-5", "N-8", "N-15", "N-18"])
    rows = _traceability_rows()
    assert "test_ticket_264_invariants_are_pinned" in rows["AC-11"]["tests"]
    invariant_rows = _invariant_rows()
    for nfr_id in ("N-3", "N-5", "N-8", "N-15", "N-18"):
        assert invariant_rows[nfr_id]["law"] and invariant_rows[nfr_id]["negation"]


def test_refresh_is_one_unauthenticated_get_with_timeout_and_single_flight() -> None:
    _assert_refresh_contract()
    boundary = _read(MOBILE / "test" / "widget_boundary_test.dart")
    assert "test('widget_refresh_is_bounded_single_flight_and_unauthenticated'" in boundary
    _assert_mobile_tests_exist_for("AC-12")


def test_health_render_and_record_selection() -> None:
    _assert_effective_health()
    provider = _kotlin("CortexWidgetProvider.kt")
    status = _kotlin_function(provider, "statusText")
    assert "widget_status_not_checked" in status
    secondary = _kotlin_function(provider, "secondaryText")
    assert "widget_secondary_format" in secondary
    assert "health.status == WidgetSnapshot.HealthStatus.OFFLINE -> time" in secondary
    assert "version.isNullOrEmpty() -> time" in secondary
    presence = _read(LIB / "src" / "state" / "widget_presence.dart")
    publish_health = _dart_method(presence, "_publishHealth")
    assert "if (health.isLoading) return" in publish_health
    assert "WidgetHealthStatus.offline" in publish_health
    assert "version: value.version" in publish_health
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "publisher_keeps_previous_health_while_loading_and_reports_offline_on_error" in controller_test
    boundary = _read(MOBILE / "test" / "widget_boundary_test.dart")
    assert "test('effective_health_is_latest_whole_record'" in boundary
    _assert_mobile_tests_exist_for("AC-13")


def test_no_periodic_poll_and_unpair_hides_refresh() -> None:
    _assert_widget_info()
    provider = _kotlin("CortexWidgetProvider.kt")
    for banned in POLL_BANNED:
        assert banned not in provider, f"widget provider uses {banned}"
    assert "Timer(" not in provider
    build_views = _kotlin_function(provider, "buildViews")
    assert "View.GONE" in build_views.split("} else {", 1)[1]
    assert "refreshIntent(" not in build_views.split("} else {", 1)[1]
    _assert_touch_target()
    resources = _read(MOBILE / "test" / "widget_resources_test.dart")
    assert "test('widget_declares_no_periodic_update'" in resources
    assert "test('widget_assets_and_touch_target'" in resources
    controller_test = _read(MOBILE / "test" / "widget_controller_test.dart")
    assert "unpaired_start_publishes_no_health_record" in controller_test
    presence = _read(LIB / "src" / "state" / "widget_presence.dart")
    assert "_healthSubscription ??= _ref.listen<AsyncValue<Health>>" in presence
    publish_pairing = _dart_method(presence, "_publishPairing")
    assert "_healthSubscription?.close()" in publish_pairing
    _assert_mobile_tests_exist_for("AC-14")


def test_widget_resources_declare_shortcuts_receiver_target_and_token_parity() -> None:
    _assert_shortcuts()
    _assert_manifest()
    _assert_widget_info()
    _assert_touch_target()
    _assert_tokens_match_dart()
    _assert_mascot_mapping()
    resources = _read(MOBILE / "test" / "widget_resources_test.dart")
    for name in (
        "shortcuts.xml declares exactly the three shortcut ids",
        "the manifest attaches the shortcuts meta-data to MainActivity",
        "widget_receiver_and_provider_info_match_contract",
        "widget_assets_and_touch_target",
        "widget_tokens_match_dart_tokens",
    ):
        assert f"'{name}'" in resources, f"widget_resources_test misses {name}"
    _assert_mobile_tests_exist_for("AC-15")


def test_ticket_265_invariants_are_pinned() -> None:
    _assert_nfr_pinning(
        "AC-16", ["N-9", "N-10", "N-11", "N-12", "N-13", "N-14", "N-19"]
    )
    rows = _traceability_rows()
    assert "test_ticket_265_invariants_are_pinned" in rows["AC-16"]["tests"]
    invariant_rows = _invariant_rows()
    for nfr_id in ("N-9", "N-10", "N-11", "N-12", "N-13", "N-14", "N-19"):
        assert invariant_rows[nfr_id]["law"] and invariant_rows[nfr_id]["negation"]


def test_demo_covers_every_acceptance_criterion_and_offline_refresh() -> None:
    script = _read(DEMO)
    match = re.search(r"STEP_TEXT\s*=\s*\{(.*?)\n\}", script, re.DOTALL)
    assert match is not None, "the demo script defines no STEP_TEXT"
    step_keys = {int(number) for number in re.findall(r"^\s*(\d+):", match.group(1), re.MULTILINE)}
    assert step_keys == set(range(1, 18)), f"demo steps cover {sorted(step_keys)}"
    for number in range(1, 18):
        assert re.search(rf"^\s*{number}:\s*\"[^\"]+\"", match.group(1), re.MULTILINE), (
            f"demo step {number} has no description"
        )
    for needle in (
        "--root",
        "--out",
        "--transcript-label",
        ".local/state/agentic-workflow/demos/mobile-home-widget/run.txt",
        "flutter test",
        "test/widget_demo_test.dart",
        "AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}",
        "def main(",
    ):
        assert needle in script, f"the demo script misses {needle!r}"
    # The script checks offline, no-poll, no-token, single-flight and the health route itself.
    for needle in (
        "offline",
        "updatePeriodMillis",
        "Authorization",
        "singleFlight",
        "compareAndSet",
        "goAsync",
        "10_000",
        "setWidgetHealth",
        "effectiveHealth",
        "clearServerState",
        "cortex_widget",
        "get_api_key",
        "health_router",
        "WidgetHealth",
    ):
        assert needle in script, f"the demo script misses the check for {needle!r}"
    for number in range(1, 18):
        assert f"def check_ac{number}(root: Path)" in script, f"the demo script misses check_ac{number}"
        assert f"{number}: check_ac{number}," in script, f"AC-{number} is not wired to a check"

    demo_test = _read(DEMO_TEST)
    for ac_id in ("AC-1", "AC-2", "AC-3", "AC-7", "AC-9", "AC-13"):
        assert f"'{ac_id} —" in demo_test, f"widget_demo_test.dart has no {ac_id} demo test"
    assert not _forbidden_feature_tokens(demo_test), "the demo test constructs a real seam"
    assert "implements LaunchSource" in demo_test and "implements WidgetBridge" in demo_test
    assert "MemoryPairingStore" in demo_test and "FakeCortexApi" in demo_test

    _assert_health_route()
    _assert_refresh_contract()
    boundary = _read(MOBILE / "test" / "widget_boundary_test.dart")
    resources = _read(MOBILE / "test" / "widget_resources_test.dart")
    assert "test('health_route_is_unauthenticated'" in boundary
    assert "test('widget_refresh_is_bounded_single_flight_and_unauthenticated'" in boundary
    assert "test('widget_declares_no_periodic_update'" in resources
    _assert_mobile_tests_exist_for("AC-17")
