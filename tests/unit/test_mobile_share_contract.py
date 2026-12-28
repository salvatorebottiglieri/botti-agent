"""The Android share entry and the channel contract, pinned from the repo files.

The Kotlin side has no Android test source set, so its half of the contract is
read here: the manifest filter that puts Cortex in the share sheet (AC-1), the
channel name, method and payload keys that Kotlin and Dart must agree on (AC-2),
and the Dart tests the spec's traceability table names for each acceptance
criterion.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
MANIFEST = ROOT / "mobile" / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
KOTLIN = (
    ROOT
    / "mobile"
    / "android"
    / "app"
    / "src"
    / "main"
    / "kotlin"
    / "com"
    / "cortex"
    / "cortex_mobile"
    / "MainActivity.kt"
)
DART_SHARE = ROOT / "mobile" / "lib" / "src" / "platform" / "share_intent.dart"
SPEC = ROOT / "docs" / "specs" / "mobile-share-intent.md"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
ANDROID = "{http://schemas.android.com/apk/res/android}"

# One entry of a traceability cell: `mobile/test/file.dart` — "test name".
MOBILE_TEST_ENTRY = re.compile(r'`(?P<path>mobile/test/[^`]+\.dart)`\s+—\s+"(?P<name>[^"]+)"')
DART_TEST_NAME = re.compile(r"\btest(?:Widgets)?\('([^']+)'")


def _main_activity() -> ET.Element:
    """The `.MainActivity` node of the real Android manifest."""
    tree = ET.parse(MANIFEST)
    manifest = tree.getroot()
    application = manifest.find("application")
    assert application is not None, "AndroidManifest.xml has no <application>"
    activity = application.find("activity")
    assert activity is not None, "AndroidManifest.xml has no <activity>"
    name = activity.get(f"{ANDROID}name")
    assert name == ".MainActivity", f"the activity is {name!r}, not .MainActivity"
    return activity


def test_manifest_offers_cortex_in_the_share_sheet_for_text_plain() -> None:
    """AC-1: ACTION_SEND + text/plain on the exported singleTop activity."""
    manifest = ET.parse(MANIFEST).getroot()
    activity = _main_activity()

    assert activity.get(f"{ANDROID}exported") == "true"
    assert activity.get(f"{ANDROID}launchMode") == "singleTop"

    filters = activity.findall("intent-filter")
    assert filters, "MainActivity has no <intent-filter>"
    share_filters = [
        intent_filter
        for intent_filter in filters
        if any(
            action.get(f"{ANDROID}name") == "android.intent.action.SEND"
            for action in intent_filter.findall("action")
        )
    ]
    assert len(share_filters) == 1, (
        f"expected one ACTION_SEND filter on MainActivity, found {len(share_filters)}"
    )
    share_filter = share_filters[0]
    categories = {
        category.get(f"{ANDROID}name") for category in share_filter.findall("category")
    }
    assert "android.intent.category.DEFAULT" in categories
    mime_types = {data.get(f"{ANDROID}mimeType") for data in share_filter.findall("data")}
    assert "text/plain" in mime_types

    permissions = [
        element.get(f"{ANDROID}name")
        for element in manifest.findall("uses-permission")
    ]
    # The share entry adds no permission of its own: the permissions belong to
    # the network, notifications (#260) and voice input (#253).
    assert permissions == [
        "android.permission.INTERNET",
        "android.permission.RECORD_AUDIO",
        "android.permission.POST_NOTIFICATIONS",
    ], permissions


def test_channel_contract_agrees_between_kotlin_and_dart() -> None:
    """AC-2: both halves name the same channel, method, keys and source fields."""
    kotlin = KOTLIN.read_text(encoding="utf-8")
    dart = DART_SHARE.read_text(encoding="utf-8")

    for name, source in (("MainActivity.kt", kotlin), ("share_intent.dart", dart)):
        assert "cortex/share" in source, f"{name} does not name the cortex/share channel"
        assert "takeSharedContent" in source, f"{name} does not name takeSharedContent"
        for key in ("mimeType", "text"):
            assert key in source, f"{name} does not carry the payload key {key!r}"

    assert "Intent.ACTION_SEND" in kotlin, "MainActivity.kt does not read ACTION_SEND"
    assert "intent.type" in kotlin, "MainActivity.kt does not read intent.type"
    assert "EXTRA_TEXT" in kotlin, "MainActivity.kt does not read EXTRA_TEXT"
    assert "pendingShare = null" in kotlin, (
        "MainActivity.kt does not clear the pending share on the answer"
    )


def _traceability_mobile_cell(ac_id: str) -> str:
    """The third column of the `## Traceability` row whose first cell is *ac_id*."""
    text = SPEC.read_text(encoding="utf-8")
    sections = text.split("## Traceability", 1)
    assert len(sections) == 2, "docs/specs/mobile-share-intent.md has no ## Traceability"
    section = sections[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")]
    for line in rows:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[0] == ac_id:
            return cells[2]
    raise AssertionError(f"the Traceability table has no row for {ac_id}")


def _mobile_tests(ac_id: str, cell: str) -> list[tuple[str, str]]:
    """Parse `` `path` — "name" `` entries of one mobile-test cell."""
    entries: list[tuple[str, str]] = []
    for part in cell.split(";"):
        match = MOBILE_TEST_ENTRY.fullmatch(part.strip())
        assert match is not None, f"{ac_id}: cannot parse mobile test entry {part.strip()!r}"
        entries.append((match["path"], match["name"]))
    assert entries, f"{ac_id}: names no mobile test"
    return entries


@pytest.mark.parametrize("ac_id", ["AC-3", "AC-4", "AC-5", "AC-6", "AC-7", "AC-8", "AC-9"])
def test_the_acceptance_criterion_names_a_mobile_test_that_exists(ac_id: str) -> None:
    """Every Dart test the spec names for *ac_id* exists, and CI runs the suite."""
    cell = _traceability_mobile_cell(ac_id)
    for relative, name in _mobile_tests(ac_id, cell):
        path = ROOT / relative
        assert path.is_file(), f"{ac_id}: {relative} does not exist"
        names = set(DART_TEST_NAME.findall(path.read_text(encoding="utf-8")))
        assert name in names, f"{ac_id}: {relative} has no test named {name!r}"

    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    mobile_job = workflow["jobs"].get("mobile")
    assert mobile_job is not None, ".github/workflows/ci.yml has no `mobile` job"
    commands = "\n".join(step.get("run", "") for step in mobile_job["steps"])
    assert "flutter test" in commands, "the mobile CI job does not run `flutter test`"
