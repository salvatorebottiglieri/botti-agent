#!/usr/bin/env python3
"""The demo of the home widget and launcher shortcuts (#250), surface ``lib``.

Walks the acceptance criteria AC-1..AC-17 of tickets #263-#265 in order against
the checkout:

* The static contracts are read directly from the repo files: shortcut XML and
  manifest, launch wiring, the module guard and its control scanner, the widget
  resources/tokens/PNG/touch target, the token boundary and store ownership,
  the bounded single-flight refresh, and the existing unauthenticated
  ``GET /health`` route.
* The public-seam Dart behaviour is exercised by
  ``mobile/test/widget_demo_test.dart`` through ``flutter test``; the steps
  AC-1, AC-2, AC-3, AC-7, AC-9 and AC-13 require their named test to appear in
  the output and the command to exit 0.

Limits: this is the hermetic ``lib`` demo. It runs no Android device and no
live Cortex server; the Kotlin/XML contracts are checked by source and resource
scans, not by executing the widget or installing an APK. ``flutter analyze``,
the full ``flutter test`` suite and ``flutter build apk --release`` are verified
separately by the mobile CI job. It needs no Python virtualenv; with
``--root <copy>`` it runs ``flutter test`` in ``<copy>/mobile``, so a copied
checkout must carry ``mobile/.dart_tool`` (or run ``flutter pub get`` there).

    python3 tests/app/demo/mobile-home-widget.py [--root DIR] [--out PATH]
                                                 [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product. Plain Python 3, stdlib only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID = "{http://schemas.android.com/apk/res/android}"

#: The repo root: tests/app/demo/mobile-home-widget.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = Path.home() / ".local/state/agentic-workflow/demos/mobile-home-widget/run.txt"

FLUTTER_COMMAND = ["flutter", "test", "test/widget_demo_test.dart", "--reporter", "expanded"]

#: The Dart demo tests the script expects in the `flutter test` output.
DEMO_TEST_ACS = (1, 2, 3, 7, 9, 13)

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "the three launcher shortcuts open their tabs with explicit VIEW intents",
    2: "New chat selects the Chat tab only, with no session or conversation change",
    3: "an unpaired shortcut waits for pairing and lands on its requested tab once",
    4: "source and dependency checks confirm the mobile CI wiring and no new dependency",
    5: "the module map, allowed edges, acyclicity and thin design kernel hold",
    6: "ticket #263 pins invariants N-1, N-2, N-4, N-6, N-7, N-16 and N-17",
    7: "the widget renders every presence and health state from the shared tokens",
    8: "the widget body opens the app without forcing a tab, the refresh stays local",
    9: "no token reaches the widget and unpair clears the server-derived snapshot",
    10: "source/guard/resource checks pass and pin the whole-record snapshot and 256 px PNG copies",
    11: "ticket #264 pins invariants N-3, N-5, N-8, N-15 and N-18",
    12: "refresh is one unauthenticated GET /health with timeouts and single-flight",
    13: "rendered health is the newest whole record; loading keeps it and errors go offline",
    14: "there is no periodic poll and an unpaired widget hides the refresh control",
    15: "source/guard/resource checks pass for shortcuts, receiver, 48 dp target and token parity",
    16: "ticket #265 pins invariants N-9, N-10, N-11, N-12, N-13, N-14 and N-19",
    17: "the health route is unauthenticated and the demo covers every criterion offline",
}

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
POLL_BANNED = ("AlarmManager", "JobScheduler", "WorkManager", "postDelayed", "scheduleAtFixedRate")
FORBIDDEN_FEATURE_TOKENS = ("MethodChannel(", "SystemLaunchSource(", "SystemWidgetBridge(")
WIDGET_DART_FILES = (
    "lib/src/platform/widget_bridge.dart",
    "lib/src/state/widget_presence.dart",
    "lib/src/state/presence.dart",
)
KOTLIN_FILES = (
    "MainActivity.kt",
    "LaunchIntents.kt",
    "WidgetChannel.kt",
    "WidgetSnapshot.kt",
    "WidgetHealthClient.kt",
    "CortexWidgetProvider.kt",
)


class Transcript:
    """The run log, flushed after every line so a crash keeps what happened."""

    def __init__(self, path: Path, header: list[str]) -> None:
        self.path = path
        self.lines: list[str] = list(header)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.flush()

    def add(self, line: str = "") -> None:
        self.lines.append(line)
        self.flush()

    def add_output(self, text: str) -> None:
        self.lines.extend(text.splitlines())
        self.flush()

    def flush(self) -> None:
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def ac_line(criterion: int, outcome: str, detail: str = "") -> str:
    line = f"AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}"
    if detail:
        line += f": {detail}"
    return line


def emit(transcript: Transcript, line: str) -> None:
    print(line, flush=True)
    transcript.add(line)


# ─── small file helpers ─────────────────────────────────────────────────────


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def read(path: Path) -> str:
    expect(path.is_file(), f"missing {path}")
    return path.read_text(encoding="utf-8")


def mobile_root(root: Path) -> Path:
    return root / "mobile"


def android_main(root: Path) -> Path:
    return mobile_root(root) / "android" / "app" / "src" / "main"


def kotlin(root: Path, name: str) -> str:
    return read(android_main(root) / "kotlin" / "com" / "cortex" / "cortex_mobile" / name)


def res(root: Path, relative: str) -> str:
    return read(android_main(root) / "res" / relative)


def lib_file(root: Path, relative: str) -> str:
    return read(mobile_root(root) / relative)


def lib_sources(root: Path) -> dict[str, str]:
    base = mobile_root(root) / "lib"
    return {
        path.relative_to(mobile_root(root)).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(base.rglob("*.dart"))
    }


def kotlin_sources(root: Path) -> dict[str, str]:
    return {name: kotlin(root, name) for name in KOTLIN_FILES}


def xml_sources(root: Path) -> dict[str, str]:
    base = android_main(root) / "res"
    return {
        path.relative_to(android_main(root)).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(base.rglob("*.xml"))
    }


def count(source: str, needle: str) -> int:
    return source.count(needle)


def brace_block(source: str, opening: int) -> str:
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


def kotlin_function(source: str, name: str) -> str:
    match = re.search(rf"\bfun\s+{re.escape(name)}\s*\(", source)
    expect(match is not None, f"Kotlin function {name} not found")
    assert match is not None
    opening = source.find("{", match.end())
    expect(opening >= 0, f"Kotlin function {name} has no body")
    return brace_block(source, opening)


def dart_method(source: str, name: str) -> str:
    match = re.search(
        rf"\b(?:void|Future<[^>]+>|bool|String\??|int|double|HomeTab\??|LaunchState|WidgetState)"
        rf"\s+{re.escape(name)}\s*\(",
        source,
    )
    expect(match is not None, f"Dart method {name} not found")
    assert match is not None
    rest = source[match.end() :]
    arrow = rest.find("=>")
    brace = rest.find("{")
    if arrow >= 0 and (brace < 0 or arrow < brace):
        return rest[arrow + 2 : rest.find(";", arrow)]
    expect(brace >= 0, f"Dart method {name} has no body")
    return brace_block(source, match.end() + brace)


def parse_xml(root: Path, relative: str) -> ET.Element:
    return ET.fromstring(res(root, relative))


def xml_attrs(element: ET.Element) -> dict[str, str]:
    return {key.replace(ANDROID, "android:"): value for key, value in element.attrib.items()}


def strings_map(root: Path) -> dict[str, str]:
    parsed = parse_xml(root, "values/strings.xml")
    return {node.get("name", ""): (node.text or "") for node in parsed.findall("string")}


def colors_map(root: Path) -> dict[str, str]:
    parsed = parse_xml(root, "values/cortex_widget_tokens.xml")
    return {
        node.get("name", ""): (node.text or "").strip().upper()
        for node in parsed.findall("color")
    }


def dimens_map(root: Path) -> dict[str, str]:
    parsed = parse_xml(root, "values/cortex_widget_tokens.xml")
    return {
        node.get("name", ""): (node.text or "").strip()
        for node in parsed.findall("dimen")
    }


# ─── static contracts ───────────────────────────────────────────────────────


def check_shortcuts(root: Path) -> None:
    shortcuts = list(parse_xml(root, "xml/shortcuts.xml").findall("shortcut"))
    expect(len(shortcuts) == 3, f"shortcuts.xml declares {len(shortcuts)} shortcuts, not 3")
    ids = [node.get(f"{ANDROID}shortcutId") for node in shortcuts]
    expect(ids == list(EXPECTED_SHORTCUTS), f"shortcut ids are {ids!r}")
    strings = strings_map(root)
    for node in shortcuts:
        shortcut_id = node.get(f"{ANDROID}shortcutId")
        assert shortcut_id is not None
        label_key, label, tab = EXPECTED_SHORTCUTS[shortcut_id]
        expect(node.get(f"{ANDROID}enabled") == "true", f"{shortcut_id} is disabled")
        expect(node.get(f"{ANDROID}icon") == "@mipmap/ic_launcher", f"{shortcut_id} icon")
        expect(node.get(f"{ANDROID}shortcutShortLabel") == f"@string/{label_key}", f"{shortcut_id} short label")
        expect(node.get(f"{ANDROID}shortcutLongLabel") == f"@string/{label_key}", f"{shortcut_id} long label")
        expect(strings.get(label_key) == label, f"{label_key} is {strings.get(label_key)!r}")
        intents = node.findall("intent")
        expect(len(intents) == 1, f"{shortcut_id} has {len(intents)} intents, not 1")
        intent = intents[0]
        expect(intent.get(f"{ANDROID}action") == "android.intent.action.VIEW", f"{shortcut_id} action")
        expect(intent.get(f"{ANDROID}data") == f"cortex://tab/{tab}", f"{shortcut_id} data URI")
        expect(intent.get(f"{ANDROID}targetPackage") == "com.cortex.cortex_mobile", f"{shortcut_id} package")
        expect(
            intent.get(f"{ANDROID}targetClass") == "com.cortex.cortex_mobile.MainActivity",
            f"{shortcut_id} class",
        )


def check_manifest(root: Path) -> None:
    manifest = ET.parse(android_main(root) / "AndroidManifest.xml").getroot()
    permissions = [node.get(f"{ANDROID}name") for node in manifest.findall("uses-permission")]
    expect(
        permissions
        == [
            "android.permission.INTERNET",
            "android.permission.RECORD_AUDIO",
            "android.permission.POST_NOTIFICATIONS",
        ],
        f"permissions are {permissions!r}",
    )
    application = manifest.find("application")
    expect(application is not None, "manifest has no <application>")
    assert application is not None
    activity = next(
        (node for node in application.findall("activity") if node.get(f"{ANDROID}name") == ".MainActivity"),
        None,
    )
    expect(activity is not None, "manifest has no .MainActivity")
    assert activity is not None
    expect(activity.get(f"{ANDROID}exported") == "true", "MainActivity not exported")
    expect(activity.get(f"{ANDROID}launchMode") == "singleTop", "MainActivity is not singleTop")
    meta = {
        node.get(f"{ANDROID}name", ""): node.get(f"{ANDROID}resource", "")
        for node in activity.findall("meta-data")
    }
    expect(meta.get("android.app.shortcuts") == "@xml/shortcuts", "shortcuts meta-data missing")
    filters = activity.findall("intent-filter")
    launcher_filters = [
        node
        for node in filters
        if any(
            action.get(f"{ANDROID}name") == "android.intent.action.MAIN"
            for action in node.findall("action")
        )
    ]
    expect(
        len(launcher_filters) == 1,
        "MainActivity does not have exactly one launcher intent filter",
    )
    launcher = launcher_filters[0]
    expect(
        {node.get(f"{ANDROID}name") for node in launcher.findall("action")}
        == {"android.intent.action.MAIN"},
        "MainActivity action filter changed",
    )
    expect(
        {node.get(f"{ANDROID}name") for node in launcher.findall("category")}
        == {"android.intent.category.LAUNCHER"},
        "MainActivity category filter changed",
    )
    manifest_text = read(android_main(root) / "AndroidManifest.xml")
    expect("BROWSABLE" not in manifest_text, "manifest exports a deep link")
    expect("cortex://" not in manifest_text, "manifest carries the internal cortex scheme")
    expect(not launcher.findall("data"), "launcher filter carries a deep-link <data>")

    receiver = next(
        (node for node in application.findall("receiver") if node.get(f"{ANDROID}name") == ".CortexWidgetProvider"),
        None,
    )
    expect(receiver is not None, "manifest has no .CortexWidgetProvider receiver")
    assert receiver is not None
    expect(receiver.get(f"{ANDROID}exported") == "false", "widget receiver must not be exported")
    actions = {node.get(f"{ANDROID}name") for node in receiver.findall("intent-filter/action")}
    expect("android.appwidget.action.APPWIDGET_UPDATE" in actions, "widget receiver update filter missing")
    receiver_meta = {
        node.get(f"{ANDROID}name", ""): node.get(f"{ANDROID}resource", "")
        for node in receiver.findall("meta-data")
    }
    expect(
        receiver_meta.get("android.appwidget.provider") == "@xml/cortex_widget_info",
        "widget receiver provider-info meta-data missing",
    )


def check_widget_info(root: Path) -> None:
    root_element = parse_xml(root, "xml/cortex_widget_info.xml")
    expect(root_element.tag == "appwidget-provider", "widget info root is not appwidget-provider")
    attrs = xml_attrs(root_element)
    expect(attrs.get("android:minWidth") == "110dp", f"minWidth is {attrs.get('android:minWidth')!r}")
    expect(attrs.get("android:minHeight") == "110dp", f"minHeight is {attrs.get('android:minHeight')!r}")
    expect(attrs.get("android:updatePeriodMillis") == "0", "updatePeriodMillis is not 0")
    expect(attrs.get("android:initialLayout") == "@layout/cortex_widget", "initialLayout changed")
    expect(attrs.get("android:description") == "@string/widget_description", "description changed")
    resize = attrs.get("android:resizeMode", "")
    expect("horizontal" in resize and "vertical" in resize, "resizeMode must allow both axes")
    expect(attrs.get("android:targetCellWidth", "2") == "2", "targetCellWidth is not 2")
    expect(attrs.get("android:targetCellHeight", "2") == "2", "targetCellHeight is not 2")


def check_strings(root: Path) -> None:
    strings = strings_map(root)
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
        expect(strings.get(name) == value, f"{name}: expected {value!r}, got {strings.get(name)!r}")
    expect(bool(strings.get("widget_description")), "widget_description is empty")


def dart_colors_dark(root: Path) -> dict[str, str]:
    source = lib_file(root, "lib/design/tokens.dart")
    block = source.split("static const dark = CortexColors(", 1)[1].split("static const light", 1)[0]
    return {
        name: f"#{value.upper()}"
        for name, value in re.findall(r"(\w+):\s*Color\(0xFF([0-9A-Fa-f]{6})\)", block)
    }


def dart_consts(root: Path, class_name: str) -> dict[str, float]:
    source = lib_file(root, "lib/design/tokens.dart")
    marker = f"abstract final class {class_name} {{"
    expect(marker in source, f"tokens.dart has no {class_name}")
    block = source.split(marker, 1)[1].split("\n}", 1)[0]
    return {
        name: float(value)
        for name, value in re.findall(r"static const (?:double|int) (\w+) = ([0-9.]+);", block)
    }


def snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def resolve_dp(value: str, dimens: dict[str, str]) -> int:
    if value.startswith("@dimen/"):
        key = value[len("@dimen/") :]
        expect(key in dimens, f"unknown dimen {value}")
        value = dimens[key]
    expect(value.endswith("dp"), f"{value!r} is not a dp dimension")
    return int(value[: -len("dp")])


def element_by_id(xml_root: ET.Element, widget_id: str) -> ET.Element:
    matches = [node for node in xml_root.iter() if node.get(f"{ANDROID}id") == widget_id]
    expect(len(matches) == 1, f"expected one element with id {widget_id}, found {len(matches)}")
    return matches[0]


def check_tokens(root: Path) -> None:
    dark = dart_colors_dark(root)
    colors = colors_map(root)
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
    ):
        xml_name = f"cortex_widget_{snake(name)}"
        expect(colors.get(xml_name) == dark[name], f"{xml_name} does not mirror CortexColors.dark.{name}")

    space = dart_consts(root, "CortexSpace")
    radius = dart_consts(root, "CortexRadius")
    size = dart_consts(root, "CortexSize")
    typography = dart_consts(root, "CortexType")
    expected_dimens = {
        "cortex_widget_space_xxs": f"{num(space['xxs'])}dp",
        "cortex_widget_space_xs": f"{num(space['xs'])}dp",
        "cortex_widget_space_sm": f"{num(space['sm'])}dp",
        "cortex_widget_space_md": f"{num(space['md'])}dp",
        "cortex_widget_space_lg": f"{num(space['lg'])}dp",
        "cortex_widget_radius_lg": f"{num(radius['lg'])}dp",
        "cortex_widget_hairline": f"{num(size['hairline'])}dp",
        "cortex_widget_mascot_size": f"{num(size['mascotInline'])}dp",
        "cortex_widget_touch_target": f"{num(size['touchTarget'])}dp",
        "cortex_widget_type_label": f"{num(typography['labelSize'])}sp",
        "cortex_widget_type_caption": f"{num(typography['captionSize'])}sp",
    }
    dimens = dimens_map(root)
    for name, value in expected_dimens.items():
        expect(dimens.get(name) == value, f"{name}: expected {value}, got {dimens.get(name)!r}")
    expect(dimens["cortex_widget_touch_target"] == "48dp", "touch target is not 48dp")
    expect(dimens["cortex_widget_mascot_size"] == "40dp", "mascot is not 40dp")
    expect(dimens["cortex_widget_radius_lg"] == "16dp", "radius is not 16dp")

    layout_text = res(root, "layout/cortex_widget.xml")
    expect(not re.search(r"#[0-9A-Fa-f]{6,8}", layout_text), "layout carries a raw colour")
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
        expect(reference in layout_text, f"layout does not use {reference}")
    expect('android:layout_height="1dp"' not in layout_text, "layout spacer carries a raw dp")
    background = res(root, "drawable/cortex_widget_background.xml")
    for reference in (
        "@color/cortex_widget_surface",
        "@color/cortex_widget_outline",
        "@dimen/cortex_widget_radius_lg",
    ):
        expect(reference in background, f"background does not use {reference}")
    expect(not re.search(r"#[0-9A-Fa-f]{6,8}", background), "background carries a raw colour")


def dart_mascot_mappings(root: Path) -> dict[str, dict[str, str]]:
    source = lib_file(root, "lib/design/mascot.dart")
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


def when_resource(source: str, function: str, state: str, kind: str) -> str:
    body = kotlin_function(source, function)
    pattern = re.compile(
        r'((?:"[^"]+"\s*(?:,\s*"[^"]+")*)|else)\s*->\s*R\.' + kind + r"\.([A-Za-z0-9_]+)"
    )
    fallback: str | None = None
    for match in pattern.finditer(body):
        condition, resource = match.group(1), match.group(2)
        if condition == "else":
            fallback = resource
            continue
        if state in re.findall(r'"([^"]+)"', condition):
            return resource
    expect(fallback is not None, f"no else branch in {function}")
    assert fallback is not None
    return fallback


def check_mascot_mapping(root: Path) -> None:
    provider = kotlin(root, "CortexWidgetProvider.kt")
    mappings = dart_mascot_mappings(root)
    strings = strings_map(root)
    colors = colors_map(root)
    dark = dart_colors_dark(root)
    states = ("idle", "thinking", "acting", "error")
    expect(set(mappings["semantics"]) == set(states), "Dart semantics do not cover every state")
    expect(set(mappings["assets"]) == set(states), "Dart assets do not cover every state")
    expect(set(mappings["rings"]) == set(states), "Dart rings do not cover every state")
    for state in states:
        expected_mascot = (
            "cortex_widget_mascot_thinking"
            if "thinking" in mappings["assets"][state]
            else "cortex_widget_mascot"
        )
        expect(
            when_resource(provider, "mascotFor", state, "drawable") == expected_mascot,
            f"widget mascot pose for {state}",
        )
        expect(
            when_resource(provider, "ringFor", state, "drawable") == f"cortex_widget_ring_{state}",
            f"widget ring drawable for {state}",
        )
        expect(
            when_resource(provider, "semanticsFor", state, "string") == f"widget_semantics_{state}",
            f"widget semantics for {state}",
        )
        expect(
            strings[f"widget_semantics_{state}"] == mappings["semantics"][state],
            f"semantics label for {state}",
        )
        ring_xml = res(root, f"drawable/cortex_widget_ring_{state}.xml")
        expect('android:shape="oval"' in ring_xml, f"ring {state} is not oval")
        expect("@dimen/cortex_widget_hairline" in ring_xml, f"ring {state} does not use the hairline")
        expect(not re.search(r"#[0-9A-Fa-f]{6,8}", ring_xml), f"ring {state} carries a raw colour")
        color_name = re.search(r"@color/([A-Za-z0-9_]+)", ring_xml)
        expect(color_name is not None, f"ring {state} references no colour token")
        assert color_name is not None
        role = mappings["rings"][state]
        expect(colors[color_name.group(1)] == dark[role], f"ring {state} colour != dark.{role}")


def check_touch_target(root: Path) -> None:
    dimens = dimens_map(root)
    expect(dimens.get("cortex_widget_touch_target") == "48dp", "cortex_widget_touch_target is not 48dp")
    layout = parse_xml(root, "layout/cortex_widget.xml")
    for widget_id in (
        "@+id/cortex_widget_root",
        "@+id/cortex_widget_mascot",
        "@+id/cortex_widget_ring",
        "@+id/cortex_widget_status",
        "@+id/cortex_widget_secondary",
        "@+id/cortex_widget_refresh",
    ):
        element_by_id(layout, widget_id)
    refresh = element_by_id(layout, "@+id/cortex_widget_refresh")
    attrs = xml_attrs(refresh)
    expect(refresh.tag == "TextView", f"refresh control is {refresh.tag}, not TextView")
    expect(
        attrs.get("android:contentDescription") == "@string/widget_refresh_description",
        "refresh control content description",
    )
    expect(attrs.get("android:clickable") == "true", "refresh control is not clickable")
    sizes = [
        resolve_dp(attrs[key], dimens)
        for key in ("android:layout_width", "android:layout_height", "android:minWidth", "android:minHeight")
        if key in attrs
    ]
    expect(bool(sizes), "refresh control declares no size")
    expect(min(sizes) >= 48, f"refresh target shrinks below 48 dp: {sizes}")
    for view_id in ("@+id/cortex_widget_status", "@+id/cortex_widget_secondary"):
        view_attrs = xml_attrs(element_by_id(layout, view_id))
        expect(view_attrs.get("android:ellipsize") == "end", f"{view_id} does not ellipsize")
        expect(view_attrs.get("android:maxLines") == "1", f"{view_id} wraps lines")


def check_pngs(root: Path) -> None:
    copies = {
        "cortex_widget_mascot.png": "assets/cortex-mascot.png",
        "cortex_widget_mascot_thinking.png": "assets/cortex-mascot-thinking.png",
    }
    for name, source_name in copies.items():
        path = android_main(root) / "res" / "drawable-nodpi" / name
        expect(path.is_file(), f"{name} does not ship")
        data = path.read_bytes()
        expect(data[:8] == b"\x89PNG\r\n\x1a\n", f"{name} is not a PNG")
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        expect(max(width, height) == 256, f"{name} long edge is {max(width, height)}, not 256")
        source_path = mobile_root(root) / source_name
        expect(source_path.is_file(), f"{source_name} does not exist")
        source_data = source_path.read_bytes()
        source_width = int.from_bytes(source_data[16:20], "big")
        source_height = int.from_bytes(source_data[20:24], "big")
        expect(
            abs(width / height - source_width / source_height) < 0.02,
            f"{name} does not preserve its aspect ratio",
        )


def token_offenders(sources: dict[str, str]) -> list[str]:
    offenders: list[str] = []
    word = re.compile(r"token", re.IGNORECASE)
    for path, source in sources.items():
        for needle in ("FlutterSecureStorage", "FlutterSharedPreferences", "cortex.token", "Authorization", "Bearer"):
            if needle in source:
                offenders.append(f"{path} references {needle}")
        if word.search(source):
            offenders.append(f"{path} mentions token")
    return offenders


def payload_keys(source: str, method: str) -> list[str]:
    match = re.search(
        rf"static Map<String, Object\?>\s+{re.escape(method)}\([^)]*\)\s*=>([\s\S]*?);",
        source,
    )
    expect(match is not None, f"WidgetWire.{method} not found")
    assert match is not None
    return re.findall(r"'(\w+)'\s*:", match.group(1))


def check_token_boundary(root: Path) -> None:
    bridge = lib_file(root, "lib/src/platform/widget_bridge.dart")
    expect(payload_keys(bridge, "pairing") == ["baseUrl"], "pairing payload keys changed")
    expect(payload_keys(bridge, "mascot") == ["state"], "mascot payload keys changed")
    expect(payload_keys(bridge, "health") == ["status", "version", "at"], "health payload keys changed")
    expect(not re.search(r"\bPairing\b", bridge), "bridge carries a Pairing object")
    expect("pairing_store" not in bridge, "bridge reads pairing storage")

    widget_dart = {path: lib_file(root, path) for path in WIDGET_DART_FILES}
    offenders = token_offenders(widget_dart)
    expect(not offenders, "; ".join(offenders))
    offenders = token_offenders(kotlin_sources(root))
    expect(not offenders, "; ".join(offenders))
    resources = {
        **xml_sources(root),
        "AndroidManifest.xml": read(android_main(root) / "AndroidManifest.xml"),
    }
    offenders = token_offenders(resources)
    expect(not offenders, "; ".join(offenders))


def check_snapshot(root: Path) -> None:
    snapshot = kotlin(root, "WidgetSnapshot.kt")
    expect('const val PREFS_NAME = "cortex_widget"' in snapshot, "prefs name changed")
    expect('const val PREFIX_APP_HEALTH = "app_health_"' in snapshot, "app prefix missing")
    expect('const val PREFIX_WIDGET_HEALTH = "widget_health_"' in snapshot, "widget prefix missing")
    expect('setOf("idle", "thinking", "acting", "error")' in snapshot, "mascot states changed")
    expect("private val LOCK = Any()" in snapshot, "store has no shared lock")
    expect("@Synchronized" not in snapshot, "per-instance synchronization remains")
    for name in (
        "setBaseUrl",
        "setMascotState",
        "setAppHealth",
        "setWidgetHealth",
        "clearServerState",
        "read",
    ):
        body = kotlin_function(snapshot, name)
        expect("synchronized(LOCK)" in body, f"{name} does not hold the shared lock")

    write_health = kotlin_function(snapshot, "writeHealth")
    expect(
        count(write_health, ".edit()") == 1 and count(write_health, ".commit()") == 1,
        "writeHealth is not one commit",
    )
    expect("KEY_APP_HEALTH" not in write_health and "KEY_WIDGET_HEALTH" not in write_health, "writeHealth hardcodes a namespace")

    set_app = kotlin_function(snapshot, "setAppHealth")
    expect("writeHealth(" in set_app, "setAppHealth does not use the whole-record writer")
    for key in ("KEY_APP_HEALTH_STATUS", "KEY_APP_HEALTH_VERSION", "KEY_APP_HEALTH_CHECKED_AT"):
        expect(key in set_app, f"setAppHealth misses {key}")
    expect("WIDGET_HEALTH" not in set_app and "widget_health" not in set_app, "setAppHealth writes widget keys")

    set_widget = kotlin_function(snapshot, "setWidgetHealth")
    expect("writeHealth(" in set_widget, "setWidgetHealth does not use the whole-record writer")
    expect("prefs.getString(KEY_BASE_URL, null)" in set_widget, "setWidgetHealth does not read base_url")
    expect("if (baseUrl == null) return" in set_widget, "setWidgetHealth writes while unpaired")
    expect(
        set_widget.index("baseUrl == null") < set_widget.index("writeHealth("),
        "setWidgetHealth writes before checking base_url",
    )
    for key in ("KEY_WIDGET_HEALTH_STATUS", "KEY_WIDGET_HEALTH_VERSION", "KEY_WIDGET_HEALTH_CHECKED_AT"):
        expect(key in set_widget, f"setWidgetHealth misses {key}")
    expect("APP_HEALTH" not in set_widget and "app_health" not in set_widget, "setWidgetHealth writes app keys")

    set_base = kotlin_function(snapshot, "setBaseUrl")
    expect("fun setBaseUrl(baseUrl: String)" in snapshot, "setBaseUrl still accepts null")
    expect(count(set_base, ".edit()") == 1 and count(set_base, ".commit()") == 1, "setBaseUrl is not one commit")
    expect("baseUrl == null" not in set_base, "setBaseUrl keeps a dead null branch")
    expect("HEALTH" not in set_base and "health" not in set_base, "setBaseUrl rewrites a health record")

    set_mascot = kotlin_function(snapshot, "setMascotState")
    expect(count(set_mascot, ".edit()") == 1 and count(set_mascot, ".commit()") == 1, "setMascotState is not one commit")
    expect("HEALTH" not in set_mascot and "health" not in set_mascot, "setMascotState rewrites a health record")

    clear_server = kotlin_function(snapshot, "clearServerState")
    expect("synchronized(LOCK)" in clear_server, "clearServerState does not hold the shared lock")
    expect(count(clear_server, ".edit()") == 1 and count(clear_server, ".commit()") == 1, "unpair is not one commit")
    for key in (
        "KEY_BASE_URL",
        "KEY_APP_HEALTH_STATUS",
        "KEY_APP_HEALTH_VERSION",
        "KEY_APP_HEALTH_CHECKED_AT",
        "KEY_WIDGET_HEALTH_STATUS",
        "KEY_WIDGET_HEALTH_VERSION",
        "KEY_WIDGET_HEALTH_CHECKED_AT",
    ):
        expect(f"remove({key})" in clear_server, f"clearServerState misses remove({key})")
    expect("KEY_MASCOT_STATE" not in clear_server and "mascot_state" not in clear_server, "unpair clears mascot")

    channel = kotlin(root, "WidgetChannel.kt")
    pair = kotlin_function(channel, "pair")
    expect("null -> snapshot.clearServerState()" in pair, "setPairing(null) does not clear server state")
    expect("snapshot.setBaseUrl(baseUrl)" in pair, "setPairing does not store the base URL")
    expect("CortexWidgetProvider.updateAll(context)" in pair, "setPairing does not re-render")
    health = kotlin_function(channel, "health")
    expect("snapshot.setAppHealth(" in health, "setHealth does not write the app record")
    expect("setWidgetHealth" not in health, "setHealth writes the widget record")

    client = kotlin(root, "WidgetHealthClient.kt")
    expect("app_health" not in client and "setAppHealth" not in client, "client writes the app record")
    provider = kotlin(root, "CortexWidgetProvider.kt")
    refresh = kotlin_function(provider, "refreshIfPaired")
    expect("setWidgetHealth(" in refresh and "setAppHealth" not in refresh, "refresh writes app health")
    for path, source in lib_sources(root).items():
        expect("widget_health" not in source, f"{path} names the native widget record")
        expect("setWidgetHealth" not in source, f"{path} calls the native-only writer")


def check_effective_health(root: Path) -> None:
    snapshot = kotlin(root, "WidgetSnapshot.kt")
    effective = kotlin_function(snapshot, "effectiveHealth")
    expect("widget.checkedAt >= app.checkedAt" in effective, "tie must pick the widget record")
    expect("return widget" in effective and "return app" in effective, "effectiveHealth must return whole records")
    expect("if (app == null) return widget" in effective, "null app record must return widget")
    expect("if (widget == null) return app" in effective, "null widget record must return app")
    for banned in (".copy(", "status =", "version =", "checkedAt =", "PREFIX_"):
        expect(banned not in effective, f"effectiveHealth mixes fields via {banned!r}")

    provider = kotlin(root, "CortexWidgetProvider.kt")
    for function in ("statusText", "secondaryText", "statusColor"):
        body = kotlin_function(provider, function)
        expect(
            "effectiveHealth(state.appHealth, state.widgetHealth)" in body,
            f"{function} does not render the effective record",
        )
        expect(body.count("state.appHealth") == 1, f"{function} reads state.appHealth directly")
        expect(body.count("state.widgetHealth") == 1, f"{function} reads state.widgetHealth directly")
    status = kotlin_function(provider, "statusText")
    expect("widget_status_not_checked" in status, "statusText misses Not checked")
    secondary = kotlin_function(provider, "secondaryText")
    expect("health.version" in secondary and "health.checkedAt" in secondary, "secondaryText mixes fields")
    expect("widget_secondary_format" in secondary, "secondaryText misses the version/time format")
    expect("formatTime(context, health.checkedAt)" in secondary, "secondaryText formats the wrong time")
    format_time = kotlin_function(provider, "formatTime")
    expect("widget_time_format" in format_time, "formatTime ignores the time format resource")
    colour = kotlin_function(provider, "statusColor")
    expect(re.search(r"HEALTHY\s*->\s*R\.color\.cortex_widget_success", colour) is not None, "healthy colour")
    expect(
        re.search(r"UNHEALTHY[\s\S]*?OFFLINE\s*->\s*R\.color\.cortex_widget_danger", colour) is not None,
        "unhealthy/offline colour",
    )


def check_refresh(root: Path) -> None:
    client = kotlin(root, "WidgetHealthClient.kt")
    provider = kotlin(root, "CortexWidgetProvider.kt")
    info = read(android_main(root) / "res" / "xml" / "cortex_widget_info.xml")

    expect('"GET"' in client, "client does not use GET")
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        expect(f'"{method}"' not in client, f"client mentions {method}")
    expect("trimEnd('/')" in client and '"/health"' in client, "client does not append /health to the base URL")
    path_literals = [
        value
        for value in re.findall(r'"([^"]*)"', client)
        if value.startswith("/") or "://" in value
    ]
    expect(path_literals == ["/health"], f"client calls paths other than /health: {path_literals}")
    expect('"components"' not in client and '"timestamp"' not in client, "client reads ignored response fields")
    expect("CONNECT_TIMEOUT_MS" in client and "READ_TIMEOUT_MS" in client, "timeouts are not named")
    expect(
        re.search(r"const val \w*CONNECT_TIMEOUT_MS\w*\s*=\s*10_000", client) is not None,
        "connect timeout is not 10_000 ms",
    )
    expect(
        re.search(r"const val \w*READ_TIMEOUT_MS\w*\s*=\s*10_000", client) is not None,
        "read timeout is not 10_000 ms",
    )
    expect(len(re.findall(r"\b10_000\b", client)) == 2, "10_000 appears outside the timeout constants")
    expect("connectTimeout = connectTimeoutMs" in client, "connectTimeout not wired")
    expect("readTimeout = readTimeoutMs" in client, "readTimeout not wired")
    expect("disconnect()" in client.split("finally {", 1)[1], "connection is not disconnected in finally")
    expect("while (" not in client, "client contains a loop")
    expect("retry" not in client.lower() and "backoff" not in client.lower(), "client retries")
    expect(count(client, "openConnection()") == 1, "client opens more than one connection")

    for source in (client, provider):
        expect("Authorization" not in source and "Bearer" not in source, "widget path sends auth")
        expect("token" not in source.lower(), "widget path mentions a token")
    expect("setRequestProperty" not in client, "client sets a request header")

    expect("AtomicBoolean" in provider, "provider lacks the single-flight flag")
    expect("compareAndSet(false, true)" in provider, "provider does not acquire the single-flight flag")
    expect("singleFlight.get()" in provider, "provider does not short-circuit a concurrent trigger")
    expect("singleFlight.set(false)" in provider, "provider never releases the flag")
    expect("goAsync()" in provider, "provider does not use goAsync")
    expect("executor.execute" in provider, "provider does not run the refresh on its executor")
    expect("pending.finish()" in provider, "provider never finishes goAsync")
    expect("newSingleThreadExecutor" in provider and "isDaemon = true" in provider, "executor shape changed")
    expect("@Volatile" in provider and "refreshing: Boolean" in provider, "refreshing flag is not volatile")
    expect(
        "singleFlight.compareAndSet(false, true)" in kotlin_function(provider, "refreshIfPaired"),
        "refreshIfPaired lacks the single-flight guard",
    )
    finally_body = kotlin_function(provider, "refreshIfPaired").split("finally {", 1)[1]
    expect("singleFlight.set(false)" in finally_body, "single-flight is not released in finally")

    on_update = kotlin_function(provider, "onUpdate")
    expect("renderWidgets(" in on_update, "onUpdate does not render the snapshot")
    expect("fetch(" not in on_update and "executor" not in on_update, "onUpdate performs a network call")
    expect('android:updatePeriodMillis="0"' in info, "updatePeriodMillis is not 0")
    for banned in POLL_BANNED:
        expect(banned not in provider, f"provider polls via {banned}")
    expect("Timer(" not in provider, "provider schedules a timer")

    fetch = kotlin_function(client, "fetch")
    expect("code in HTTP_SUCCESS_RANGE" in fetch, "client does not check the 2xx range")
    expect("offline(System.currentTimeMillis())" in fetch, "failure does not store offline")
    parse = kotlin_function(client, "parseHealth")
    expect("offline(now)" in parse, "malformed JSON does not store offline")
    expect('"healthy"' in parse and '"unhealthy"' in parse, "parseHealth misses the wire statuses")
    offline_start = client.index("fun offline(")
    offline = client[offline_start : offline_start + 300]
    expect("HealthStatus.OFFLINE" in offline and "version = null" in offline, "offline record shape changed")


def check_health_route(root: Path) -> None:
    health = read(root / "src" / "cortex" / "api" / "routes" / "health.py")
    main = read(root / "src" / "cortex" / "api" / "main.py")
    schemas = read(root / "src" / "cortex" / "api" / "schemas.py")
    expect("@router.get(" in health, "health route is not a GET")
    expect('APIRouter(prefix="/health"' in health, "health router prefix changed")
    for banned in ("get_api_key", "Authorization", "HTTPBearer", "Security("):
        expect(banned not in health, f"health route references {banned}")
    mount = main.index("include_router(health_router)")
    protected = main.index("# Protected routes")
    expect(mount < protected, "health_router is mounted after the protected routes")
    start = schemas.index("class HealthResponse")
    block = schemas[start : start + 400]
    for field in ("status:", "components:", "version:", "timestamp:"):
        expect(field in block, f"HealthResponse misses {field}")
    for directory in (root / "src" / "cortex", root / "migrations"):
        for path in directory.rglob("*.py"):
            expect("widget" not in path.read_text(encoding="utf-8").lower(), f"{path} mentions the widget")


def check_launch(root: Path) -> None:
    shortcuts = res(root, "xml/shortcuts.xml")
    tabs = lib_file(root, "lib/src/state/tabs.dart")
    controller = lib_file(root, "lib/src/state/launch_controller.dart")
    intents = kotlin(root, "LaunchIntents.kt")
    main = kotlin(root, "MainActivity.kt")
    launch_source = lib_file(root, "lib/src/platform/launch_source.dart")

    for tab in ("chat", "goals", "status"):
        expect(f"cortex://tab/{tab}" in shortcuts, f"shortcuts.xml misses cortex://tab/{tab}")
        expect(f"'{tab}' => HomeTab.{tab}" in tabs, f"tabs.dart misses the {tab} mapping")
    expect("_ => null" in tabs, "tabs.dart does not ignore unknown shortcut ids")
    expect("HomeTab build() => HomeTab.chat" in tabs, "the default tab is no longer Chat")
    expect('const val SCHEME = "cortex"' in intents, "LaunchIntents scheme changed")
    expect('const val HOST_TAB = "tab"' in intents, "LaunchIntents host changed")
    expect('setOf("chat", "goals", "status")' in intents, "LaunchIntents accepts other ids")
    expect("if (segments.size != 1) return null" in intents, "LaunchIntents accepts multi-segment paths")

    request = dart_method(controller, "_request")
    expect("homeTabFromShortcutId(id)" in request, "_request does not map shortcut ids")
    expect("if (tab == null) return" in request, "_request does not ignore unknown ids")
    expect("ref.read(pairingProvider).value != null" in request, "_request ignores pairing")
    expect("ref.read(tabProvider.notifier).select(tab)" in request, "_request does not select the tab")
    expect("LaunchState(pending: id)" in request, "_request does not hold a pending tab")
    expect("_request(id)" in dart_method(controller, "_onOpenTab"), "warm openTab is not routed")

    for source in (controller, tabs):
        for banned in ("createSession", "chatProvider", "sessionsProvider", ".clear("):
            expect(banned not in source, f"{banned} in the launch path is a side effect")
    expect("SELECT" not in shortcuts.upper(), "a shortcut is not an explicit VIEW intent")
    expect("'cortex/launch'" in launch_source and '"cortex/launch"' in main, "launch channel names differ")
    expect("invokeMethod<String>('initialTab')" in launch_source, "Dart does not ask initialTab")
    expect("call.method != 'openTab'" in launch_source, "Dart does not filter openTab")
    expect("MissingPluginException" in launch_source and "PlatformException" in launch_source, "seam does not swallow errors")
    expect('channel.invokeMethod("openTab", tab)' in main, "MainActivity does not invoke openTab")


def check_pending(root: Path) -> None:
    main = kotlin(root, "MainActivity.kt")
    controller = lib_file(root, "lib/src/state/launch_controller.dart")
    launch_source = lib_file(root, "lib/src/platform/launch_source.dart")
    app = lib_file(root, "lib/app.dart")

    configure = kotlin_function(main, "configureFlutterEngine")
    expect("pendingTab = LaunchIntents.tabIdFrom(intent)" in configure, "cold start does not parse the tab")
    expect(
        re.search(r'"initialTab" -> \{[\s\S]*?result\.success\(pendingTab\)[\s\S]*?pendingTab = null', configure)
        is not None,
        "initialTab is not answered and cleared once",
    )
    on_new_intent = kotlin_function(main, "onNewIntent")
    expect("setIntent(intent)" in on_new_intent, "onNewIntent does not adopt the new intent")
    expect("LaunchIntents.tabIdFrom(intent) ?: return" in on_new_intent, "onNewIntent ignores the shortcut URI")
    expect("pendingTab = tab" in on_new_intent, "warm intent before the channel is lost")
    expect('channel.invokeMethod("openTab", tab)' in on_new_intent, "warm intent does not reach Dart")

    build = dart_method(controller, "build")
    expect("source.setTabHandler(_onOpenTab)" in build, "controller installs no warm listener")
    expect("ref.listen(pairingProvider" in build, "controller does not watch pairing")
    expect("if (next.value != null) _applyPending()" in build, "controller does not apply the pending tab")
    expect("unawaited(Future<void>.microtask(_consumeInitialTab))" in build, "controller does not consume initialTab")
    consume = dart_method(controller, "_consumeInitialTab")
    expect(count(consume, "initialTab()") == 1, "initialTab is asked more than once")
    expect("_request(id)" in consume, "initialTab is not routed to _request")
    apply_pending = dart_method(controller, "_applyPending")
    expect("if (pending == null) return" in apply_pending, "applyPending lacks the empty guard")
    expect(
        apply_pending.index("state = const LaunchState()") < apply_pending.index("select(tab)"),
        "the pending tab is not cleared before it is applied",
    )
    expect(count(apply_pending, "select(tab)") == 1, "the pending tab is applied more than once")
    expect("Future<String?> initialTab()" in launch_source, "launch seam shape changed")
    handler = launch_source.split("void setTabHandler", 1)[1]
    expect("channel.setMethodCallHandler(null)" in handler, "clearing the handler is not supported")
    expect("if (arguments is! String) return null" in handler, "openTab accepts non-string arguments")
    expect("if (pairing.value == null)" in app, "app does not gate the shell on pairing")
    expect("home = const PairingScreen();" in app, "unpaired start does not show PairingScreen")
    expect("home = const HomeShell();" in app, "paired start does not show HomeShell")
    expect("ref.watch(launchControllerProvider);" in app, "app does not watch the launch controller")


def check_publisher(root: Path) -> None:
    presence = lib_file(root, "lib/src/state/widget_presence.dart")
    mapping = lib_file(root, "lib/src/state/presence.dart")
    providers = lib_file(root, "lib/src/state/providers.dart")
    app = lib_file(root, "lib/app.dart")
    bridge = lib_file(root, "lib/src/platform/widget_bridge.dart")

    expect("fireImmediately: true" in presence, "publisher does not publish on startup")
    for provider in ("pairingProvider", "chatProvider", "healthProvider"):
        expect(provider in presence, f"publisher does not listen to {provider}")
    publish_pairing = dart_method(presence, "_publishPairing")
    expect("final baseUrl = pairing.value?.baseUrl" in publish_pairing, "pairing push reads the wrong value")
    expect("_bridge.setPairing(baseUrl)" in publish_pairing, "publisher does not push the base URL")
    expect("if (baseUrl == null)" in publish_pairing, "unpair is not handled")
    closing = publish_pairing.split("if (baseUrl == null)", 1)[1].split("else", 1)[0]
    expect("_healthSubscription?.close()" in closing, "unpair does not close the health subscription")
    expect("_publishHealth" not in closing, "unpair pushes a health record")
    expect("_ref.listen<AsyncValue<Health>>(" in publish_pairing, "paired publisher does not listen to health")
    publish_mascot = dart_method(presence, "_publishMascot")
    expect("presenceState(chat)" in publish_mascot, "publisher does not use presenceState")
    expect("_bridge.setMascotState(state)" in publish_mascot, "publisher does not push the mascot")
    publish_health = dart_method(presence, "_publishHealth")
    expect("if (health.isLoading) return" in publish_health, "loading overwrites the previous health")
    expect("if (health.hasError)" in publish_health, "error result is not handled")
    expect("WidgetHealthStatus.offline" in publish_health, "health error does not map to offline")
    expect("value.status == 'healthy'" in publish_health, "healthy is not mapped from the wire status")
    expect("version: value.version" in publish_health, "version is not pushed")
    expect("at: DateTime.now()" in publish_health, "timestamp is not pushed")

    expect("ref.watch(widgetPresenceControllerProvider);" in app, "app does not watch the publisher")
    expect("Provider<WidgetBridge> widgetBridgeProvider" in providers, "widgetBridgeProvider missing")
    expect("const SystemWidgetBridge()" in providers, "widget bridge default is not the system seam")
    expect("Provider<LaunchSource> launchSourceProvider" in providers, "launchSourceProvider missing")
    expect("const SystemLaunchSource()" in providers, "launch source default is not the system seam")

    expect("if (turn == null) return MascotState.idle;" in mapping, "no turn must be idle")
    expect("MascotState.acting" in mapping and "MascotState.thinking" in mapping, "streaming presence mapping")
    expect("TurnStatus.failed || TurnStatus.disconnected => MascotState.error" in mapping, "error presence mapping")
    expect("TurnStatus.awaitingAnswer => MascotState.idle" in mapping, "awaiting answer presence mapping")
    expect("TurnStatus.complete || TurnStatus.incomplete => MascotState.idle" in mapping, "complete mapping")
    for path, source in lib_sources(root).items():
        if path != "lib/src/state/presence.dart":
            expect("MascotState presenceState(" not in source, f"{path} defines a second presenceState")

    expect("cortex/widget" in bridge, "Dart bridge does not name cortex/widget")
    channel = kotlin(root, "WidgetChannel.kt")
    expect('CHANNEL = "cortex/widget"' in channel, "Kotlin channel name differs")
    for method in ("setPairing", "setMascotState", "setHealth"):
        expect(f"'{method}'" in bridge or f'"{method}"' in bridge, f"bridge misses {method}")
        expect(f'"{method}"' in channel, f"WidgetChannel misses {method}")


def check_deps(root: Path) -> None:
    pubspec = read(mobile_root(root) / "pubspec.yaml")

    def section(name: str) -> set[str]:
        lines = pubspec.splitlines()
        start = lines.index(f"{name}:") + 1
        names: set[str] = set()
        for line in lines[start:]:
            if line and not line.startswith(" "):
                break
            match = re.match(r"^  (\w+):", line)
            if match:
                names.add(match.group(1))
        return names

    deps = section("dependencies") - {"flutter"}
    expect(deps == EXPECTED_DEPS, f"pubspec dependencies changed: {sorted(deps)}")
    dev = section("dev_dependencies") - {"flutter_test"}
    expect(dev == {"flutter_lints"}, f"pubspec dev_dependencies changed: {sorted(dev)}")
    gradle = read(mobile_root(root) / "android" / "app" / "build.gradle.kts")
    expect(count(gradle, "implementation(") == 0, "build.gradle.kts adds an implementation dependency")


def check_ci(root: Path) -> None:
    workflow = read(root / ".github" / "workflows" / "ci.yml")
    expect("\n  mobile:\n" in workflow, "ci.yml has no mobile job")
    section = workflow.split("\n  mobile:\n", 1)[1]
    next_job = re.search(r"\n  \w+:\n", section)
    if next_job is not None:
        section = section[: next_job.start()]
    expect("working-directory: mobile" in section, "the mobile job does not run in mobile/")
    for command in ("flutter pub get", "flutter analyze", "flutter test", "flutter build apk --release"):
        expect(command in section, f"the mobile CI job does not run {command!r}")


def check_module_guard(root: Path) -> None:
    guard = read(mobile_root(root) / "test" / "architecture_boundaries_test.dart")
    for name in (
        "module_map_matches_lib_layout",
        "only_allowed_area_edges",
        "no_cyclic_area_imports",
        "design_imports_no_module",
        "feature_tests_inject_platform_seams",
        "the scanner can fail",
    ):
        expect(f"test('{name}'" in guard, f"architecture_boundaries_test misses {name}")
    for helper in (
        "disallowedEdges",
        "areaGraph",
        "findCycle",
        "importsOutsideArea",
        "channelOffenders",
        "forbiddenTokensIn",
        "featureTestOffenders",
    ):
        expect(f"{helper}(" in guard, f"guard misses {helper}")
    expect("expect(disallowedEdges(stateToUi), isNotEmpty);" in guard, "guard has no control edge")
    expect("findCycle(" in guard and "isNotNull" in guard, "guard has no cycle control")
    expect("expect(importsOutsideArea(designToState, 'design'), isNotEmpty);" in guard, "no design control")
    expect("expect(areaOf('lib/extra/thing.dart'), isNull);" in guard, "no undeclared-area control")
    expect("expect(channelOffenders(channelOutside), isNotEmpty);" in guard, "no channel control")
    expect("forbiddenTokensIn('const source = SystemLaunchSource();')" in guard, "no feature-test control")

    sources = lib_sources(root)
    for path, source in sources.items():
        expect(area_of(path) is not None, f"{path} is not in a declared area")
    expect(not disallowed_edges(sources), "disallowed area edge present")
    expect(find_cycle(area_graph(sources)) is None, "area import cycle present")
    expect(
        not [
            path
            for path, source in sources.items()
            if not path.startswith("lib/src/platform/") and "MethodChannel(" in source
        ],
        "MethodChannel outside lib/src/platform/",
    )
    for path, source in sources.items():
        if not path.startswith("lib/design/"):
            continue
        for specifier in dart_imports(source):
            if specifier.startswith("dart:") or specifier.startswith("package:flutter/"):
                continue
            expect(not specifier.startswith("package:"), f"{path} imports {specifier}")
            target = resolve_import(path, specifier)
            expect(target is not None and target.startswith("lib/design/"), f"{path} imports {specifier}")
    for name in ("widget_controller_test.dart", "widget_boundary_test.dart", "widget_resources_test.dart"):
        source = read(mobile_root(root) / "test" / name)
        for token in FORBIDDEN_FEATURE_TOKENS:
            expect(token not in source, f"{name} constructs a real seam: {token}")
    for area, area_root in AREA_ROOTS.items():
        expect(f"'{area}': '{area_root}'" in guard, f"guard areaRoots misses {area} -> {area_root}")
    # Independent control violations are caught.
    expect(bool(disallowed_edges({"lib/src/state/x.dart": "import '../ui/y.dart';"})), "scanner cannot fail")
    expect(find_cycle({"state": {"ui"}, "ui": {"state"}}) is not None, "cycle scanner cannot fail")


def normalize(path: str) -> str:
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


def area_of(lib_path: str) -> str | None:
    path = normalize(lib_path)
    for area, area_root in AREA_ROOTS.items():
        if area_root.endswith(".dart"):
            if path == area_root:
                return area
        elif path.startswith(f"{area_root}/"):
            return area
    return None


def dart_imports(source: str) -> list[str]:
    return re.findall(r"""^\s*(?:import|export)\s+['"]([^'"]+)['"]""", source, re.MULTILINE)


def resolve_import(from_path: str, specifier: str) -> str | None:
    if specifier.startswith("dart:"):
        return None
    if specifier.startswith("package:cortex_mobile/"):
        return normalize(f"lib/{specifier[len('package:cortex_mobile/'):]}")
    if specifier.startswith("package:"):
        return None
    directory = from_path.rsplit("/", 1)[0] if "/" in from_path else ""
    return normalize(f"{directory}/{specifier}")


def disallowed_edges(sources: dict[str, str]) -> list[str]:
    offenders: list[str] = []
    for path, source in sources.items():
        from_area = area_of(path)
        if from_area is None:
            offenders.append(f"{path} is undeclared")
            continue
        for specifier in dart_imports(source):
            target = resolve_import(path, specifier)
            if target is None:
                continue
            to_area = area_of(target)
            if to_area is None or to_area == from_area:
                continue
            if to_area not in ALLOWED_EDGES[from_area]:
                offenders.append(f"{path} -> {target}")
    return offenders


def area_graph(sources: dict[str, str]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {area: set() for area in ALLOWED_EDGES}
    for path, source in sources.items():
        from_area = area_of(path)
        if from_area is None:
            continue
        for specifier in dart_imports(source):
            target = resolve_import(path, specifier)
            if target is None:
                continue
            to_area = area_of(target)
            if to_area is None or to_area == from_area:
                continue
            graph[from_area].add(to_area)
    return graph


def find_cycle(graph: dict[str, set[str]]) -> list[str] | None:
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


def check_design_docs(root: Path) -> None:
    design = read(root / "docs" / "design" / "mobile-home-widget.md")
    spec = read(root / "docs" / "specs" / "mobile-home-widget.md")
    for heading in (
        "## Decision — native AppWidgetProvider",
        "## Decision — separate app and widget health records",
        "## Decision — shortcuts navigate only",
    ):
        expect(heading in design, f"design doc misses {heading}")
    expect(design.count("Owner sign-off**: 2026-12-28") >= 3, "design decisions lack a dated owner sign-off")
    expect("Approva piani, review suggerito (Recommended)" in design, "design doc lacks the owner quote")
    for decision in ("**D1 —", "**D2 —", "**D3 —", "**D4 —", "**D5 —", "**D6 —", "**D7 —", "**D8 —", "**D9 —", "**D10 —"):
        expect(decision in spec, f"spec misses {decision}")
    for invariant in range(1, 20):
        expect(f"| N-{invariant} |" in spec, f"spec misses invariant N-{invariant}")


def traceability_rows(root: Path) -> dict[str, dict[str, str]]:
    text = read(root / "docs" / "specs" / "mobile-home-widget.md")
    expect("## Traceability" in text, "spec has no ## Traceability")
    section = text.split("## Traceability", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"AC-\d+", cells[0]):
            rows[cells[0]] = {"tests": cells[1], "mobile": cells[2], "nfr": cells[3]}
    return rows


def check_nfr_pin(root: Path, ac_id: str, expected: list[str]) -> None:
    rows = traceability_rows(root)
    expect(ac_id in rows, f"traceability has no row for {ac_id}")
    nfrs = re.findall(r"N-\d+", rows[ac_id]["nfr"])
    expect(nfrs == expected, f"{ac_id} NFRs are {nfrs}, not {expected}")
    contract = read(root / "tests" / "unit" / "test_mobile_home_widget_contract.py")
    for nfr in expected:
        number = nfr.split("-", 1)[1]
        expect(
            re.search(rf"^def test_invariant_n{number}_\w+\(", contract, re.MULTILINE) is not None,
            f"contract test misses test_invariant_n{number}",
        )


def names_test(root: Path, relative: str, name: str) -> None:
    source = read(mobile_root(root) / relative)
    pattern = re.compile(
        r"""(?<![\w$])(?:test|testWidgets)\s*\(\s*(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')""",
        re.DOTALL,
    )
    for match in pattern.finditer(source):
        line_start = source.rfind("\n", 0, match.start()) + 1
        if "//" in source[line_start : match.start()]:
            continue
        if (match.group(1) or match.group(2)) == name:
            return
    raise AssertionError(f"{relative} has no test named {name!r}")


# ─── the 17 acceptance criteria ─────────────────────────────────────────────


def check_ac1(root: Path) -> None:
    check_shortcuts(root)
    check_manifest(root)
    check_launch(root)


def check_ac2(root: Path) -> None:
    tabs = lib_file(root, "lib/src/state/tabs.dart")
    controller = lib_file(root, "lib/src/state/launch_controller.dart")
    expect("'chat' => HomeTab.chat" in tabs, "New chat does not map to the Chat tab")
    for source in (controller, tabs):
        for banned in ("createSession", "chatProvider", ".clear("):
            expect(banned not in source, f"{banned} in the launch path is a side effect")
    request = dart_method(controller, "_request")
    expect("ref.read(tabProvider.notifier).select(tab)" in request, "_request does not select the tab")
    shortcuts = res(root, "xml/shortcuts.xml")
    expect('android:shortcutId="new_chat"' in shortcuts, "new_chat shortcut missing")
    expect('android:data="cortex://tab/chat"' in shortcuts, "new_chat does not target chat")
    names_test(root, "test/widget_controller_test.dart", "new_chat_never_creates_a_session_or_clears_the_conversation")


def check_ac3(root: Path) -> None:
    check_pending(root)
    names_test(root, "test/widget_controller_test.dart", "unpaired_launch_waits_then_lands_on_requested_tab")
    names_test(root, "test/widget_controller_test.dart", "unpaired_cold_shortcut_waits_then_lands_on_requested_tab")


def check_ac4(root: Path) -> None:
    check_ci(root)
    check_deps(root)
    check_shortcuts(root)
    check_strings(root)
    shortcuts = res(root, "xml/shortcuts.xml")
    expect("@mipmap/ic_launcher" in shortcuts, "shortcut icons do not reuse the app icon")
    expect("shortcutShortLabel" in shortcuts and "shortcutLongLabel" in shortcuts, "shortcut labels missing")


def check_ac5(root: Path) -> None:
    check_module_guard(root)


def check_ac6(root: Path) -> None:
    check_nfr_pin(root, "AC-6", ["N-1", "N-2", "N-4", "N-6", "N-7", "N-16", "N-17"])
    names_test(root, "test/architecture_boundaries_test.dart", "module_map_matches_lib_layout")
    names_test(root, "test/architecture_boundaries_test.dart", "the scanner can fail")


def check_ac7(root: Path) -> None:
    check_strings(root)
    check_tokens(root)
    check_mascot_mapping(root)
    check_publisher(root)
    provider = kotlin(root, "CortexWidgetProvider.kt")
    for function in ("statusText", "secondaryText", "statusColor", "mascotFor", "ringFor", "semanticsFor", "buildViews"):
        kotlin_function(provider, function)


def check_ac8(root: Path) -> None:
    provider = kotlin(root, "CortexWidgetProvider.kt")
    body = kotlin_function(provider, "bodyIntent")
    expect("Intent.ACTION_MAIN" in body and "Intent.CATEGORY_LAUNCHER" in body, "body tap is not the launcher intent")
    expect("MainActivity::class.java" in body, "body tap does not open MainActivity")
    expect("PendingIntent.getActivity" in body, "body tap is not an activity PendingIntent")
    expect("ACTION_REFRESH" not in body, "body tap refreshes instead of opening the app")
    expect("cortex://" not in body and "putExtra" not in body and "setData" not in body, "body tap forces a tab")
    expect("openTab" not in body, "body tap invokes the launch channel")
    refresh = kotlin_function(provider, "refreshIntent")
    expect("setClass(" in refresh and "CortexWidgetProvider::class.java" in refresh, "refresh is not explicit")
    expect("setAction(ACTION_REFRESH)" in refresh, "refresh action missing")
    expect("PendingIntent.getBroadcast" in refresh, "refresh is not a broadcast")
    expect("FLAG_IMMUTABLE" in refresh, "refresh PendingIntent is mutable")
    expect('ACTION_REFRESH = "com.cortex.cortex_mobile.action.REFRESH_WIDGET"' in provider, "refresh action changed")
    build_views = kotlin_function(provider, "buildViews")
    expect(
        "views.setOnClickPendingIntent(R.id.cortex_widget_root, bodyIntent(context))" in build_views,
        "the widget body is not wired to the launcher intent",
    )
    expect("refreshIntent(context)" in build_views, "the refresh control is not wired")
    check_widget_info(root)


def check_ac9(root: Path) -> None:
    check_token_boundary(root)
    check_snapshot(root)
    names_test(root, "test/widget_boundary_test.dart", "no_token_in_widget_snapshot")
    names_test(root, "test/widget_boundary_test.dart", "cortex_widget_owned_by_native_widget")


def check_ac10(root: Path) -> None:
    names_test(root, "test/widget_boundary_test.dart", "snapshot_app_health_keys_are_one_whole_record")
    names_test(root, "test/widget_resources_test.dart", "widget_assets_are_256px_png_copies")
    check_pngs(root)
    check_snapshot(root)
    check_deps(root)


def check_ac11(root: Path) -> None:
    check_nfr_pin(root, "AC-11", ["N-3", "N-5", "N-8", "N-15", "N-18"])
    check_design_docs(root)
    check_tokens(root)
    check_mascot_mapping(root)
    check_token_boundary(root)
    check_publisher(root)


def check_ac12(root: Path) -> None:
    check_refresh(root)
    check_widget_info(root)


def check_ac13(root: Path) -> None:
    check_effective_health(root)
    check_publisher(root)
    names_test(root, "test/widget_boundary_test.dart", "effective_health_is_latest_whole_record")
    names_test(
        root,
        "test/widget_controller_test.dart",
        "publisher_keeps_previous_health_while_loading_and_reports_offline_on_error",
    )


def check_ac14(root: Path) -> None:
    check_widget_info(root)
    provider = kotlin(root, "CortexWidgetProvider.kt")
    for banned in POLL_BANNED:
        expect(banned not in provider, f"provider uses {banned}")
    expect("Timer(" not in provider, "provider schedules a timer")
    build_views = kotlin_function(provider, "buildViews")
    unpaired_branch = build_views.split("} else {", 1)[1]
    expect("View.GONE" in unpaired_branch, "unpaired widget does not hide the refresh control")
    expect("refreshIntent(" not in unpaired_branch, "unpaired widget wires the refresh control")
    check_touch_target(root)
    names_test(root, "test/widget_resources_test.dart", "widget_declares_no_periodic_update")
    names_test(root, "test/widget_resources_test.dart", "widget_assets_and_touch_target")
    names_test(root, "test/widget_controller_test.dart", "unpaired_start_publishes_no_health_record")
    presence = lib_file(root, "lib/src/state/widget_presence.dart")
    expect("_healthSubscription ??= _ref.listen<AsyncValue<Health>>" in presence, "publisher subscribes health unguarded")
    publish_pairing = dart_method(presence, "_publishPairing")
    expect("_healthSubscription?.close()" in publish_pairing, "unpair keeps the health subscription")


def check_ac15(root: Path) -> None:
    check_shortcuts(root)
    check_manifest(root)
    check_widget_info(root)
    check_touch_target(root)
    check_tokens(root)
    check_mascot_mapping(root)
    for name in (
        "shortcuts.xml declares exactly the three shortcut ids",
        "the manifest attaches the shortcuts meta-data to MainActivity",
        "widget_receiver_and_provider_info_match_contract",
        "widget_assets_and_touch_target",
        "widget_tokens_match_dart_tokens",
    ):
        names_test(root, "test/widget_resources_test.dart", name)


def check_ac16(root: Path) -> None:
    check_nfr_pin(root, "AC-16", ["N-9", "N-10", "N-11", "N-12", "N-13", "N-14", "N-19"])


def check_ac17(root: Path) -> None:
    check_health_route(root)
    check_refresh(root)
    check_widget_info(root)
    script = read(Path(__file__).resolve())
    expect(set(STEP_TEXT) == set(range(1, 18)), "STEP_TEXT does not cover AC-1..AC-17")
    expect(all(STEP_TEXT.values()), "a demo step has no description")
    expect(bool(DEMO_TEST_ACS), "the demo test criteria are empty")
    demo_test = read(mobile_root(root) / "test" / "widget_demo_test.dart")
    for criterion in DEMO_TEST_ACS:
        expect(f"'AC-{criterion} —" in demo_test, f"widget_demo_test.dart has no AC-{criterion} test")
    for token in FORBIDDEN_FEATURE_TOKENS:
        expect(token not in demo_test, f"widget_demo_test.dart constructs a real seam: {token}")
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
    ):
        expect(needle in script, f"the demo script has no check for {needle!r}")
    expect("f\"AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}\"" in script, "AC line format changed")
    names_test(root, "test/widget_boundary_test.dart", "health_route_is_unauthenticated")
    names_test(root, "test/widget_boundary_test.dart", "widget_refresh_is_bounded_single_flight_and_unauthenticated")
    names_test(root, "test/widget_resources_test.dart", "widget_declares_no_periodic_update")


AC_CHECKS = {
    1: check_ac1,
    2: check_ac2,
    3: check_ac3,
    4: check_ac4,
    5: check_ac5,
    6: check_ac6,
    7: check_ac7,
    8: check_ac8,
    9: check_ac9,
    10: check_ac10,
    11: check_ac11,
    12: check_ac12,
    13: check_ac13,
    14: check_ac14,
    15: check_ac15,
    16: check_ac16,
    17: check_ac17,
}


# ─── the flutter demo test ───────────────────────────────────────────────────


def run_flutter_test(root: Path, transcript: Transcript) -> tuple[str, int | None]:
    """Run the demo test; return its output and exit code (None if flutter is missing)."""
    mobile = root / "mobile"
    if not mobile.is_dir():
        raise RuntimeError(f"{mobile} does not exist; pass --root with the repo checkout")
    transcript.add("")
    transcript.add("$ " + " ".join(FLUTTER_COMMAND))
    transcript.add(f"cwd: {mobile}")
    try:
        completed = subprocess.run(
            FLUTTER_COMMAND,
            cwd=str(mobile),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        message = "error: `flutter` is not on PATH; install Flutter to run the demo"
        print(message, flush=True)
        transcript.add(message)
        return "", None

    output = completed.stdout or ""
    transcript.add("--- output ---")
    transcript.add_output(output)
    transcript.add("--- end output ---")
    transcript.add(f"exit: {completed.returncode}")
    return output, completed.returncode


def names_criterion(output: str, criterion: int) -> bool:
    return any(f"AC-{criterion} —" in line for line in output.splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demo of the mobile home widget and launcher shortcuts (#250) on the lib surface.",
    )
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help="the checkout to drive (default: the repo root)",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="where the transcript is written",
    )
    parser.add_argument(
        "--transcript-label",
        default="",
        help="an optional label recorded in the transcript header",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    header = [
        "demo mobile-home-widget — launcher shortcuts and home widget presence (#250)",
        "limits: hermetic `lib` demo — no Android device or live Cortex; Kotlin/XML contracts are "
        "checked by source/resource scans (not by running the APK); flutter analyze, the full "
        "flutter test suite and flutter build apk --release are verified separately by mobile CI",
    ]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        output, returncode = run_flutter_test(root, transcript)
        for criterion in range(1, 18):
            problems: list[str] = []
            try:
                AC_CHECKS[criterion](root)
            except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on an exception
                problems.append(f"{type(exc).__name__}: {exc}")
            if criterion in DEMO_TEST_ACS:
                if returncode is None:
                    problems.append("`flutter` is not on PATH")
                elif returncode != 0:
                    problems.append(f"flutter test exited {returncode}")
                elif not names_criterion(output, criterion):
                    problems.append(f"the flutter test output does not name AC-{criterion}")
            if problems:
                failed.append(f"AC-{criterion}")
                emit(transcript, ac_line(criterion, "FAILED", "; ".join(problems)))
            else:
                emit(transcript, ac_line(criterion, "ok"))

        if failed:
            emit(transcript, f"failed: {', '.join(failed)}")
            transcript.add("exit: 1")
            return 1
        transcript.add("exit: 0")
        return 0
    except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on an exception
        message = f"error: {type(exc).__name__}: {exc}"
        print(message, flush=True)
        transcript.add(message)
        transcript.add("exit: 1")
        return 1


if __name__ == "__main__":
    sys.exit(main())
