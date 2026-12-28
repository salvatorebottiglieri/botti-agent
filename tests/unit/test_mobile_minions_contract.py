"""The read-only minions surface, pinned from the real Dart and repository files.

Traceability for the acceptance criteria AC-1..AC-7 of ticket #270 names one
Python check per row in ``docs/specs/mobile-minions.md``. The Dart suite is the
behaviour test of the client, and this module checks that the tests named in the
traceability table exist in the real ``mobile/test/*.dart`` files, that the
source carries the pinned contracts (the passive Status card, the detail and
list states, the read-only boundary and the lack of any new dependency, route
or migration), that CI runs analyze, test and the release build, that
``docs/specs/mobile-app.md`` no longer defers the minions surface, and that the
demo script and its demo test cover AC-1..AC-7.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SPEC = ROOT / "docs" / "specs" / "mobile-minions.md"
MOBILE_APP_SPEC = ROOT / "docs" / "specs" / "mobile-app.md"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
PUBSPEC = ROOT / "mobile" / "pubspec.yaml"
STATUS_SCREEN = ROOT / "mobile" / "lib" / "src" / "ui" / "status_screen.dart"
MINIONS_SCREEN = ROOT / "mobile" / "lib" / "src" / "ui" / "minions_screen.dart"
CORTEX_API = ROOT / "mobile" / "lib" / "src" / "api" / "cortex_api.dart"
MINION_ROUTES = ROOT / "src" / "cortex" / "api" / "routes" / "minions.py"
MINIONS_TEST = ROOT / "mobile" / "test" / "minions_test.dart"
API_CLIENT_TEST = ROOT / "mobile" / "test" / "api_client_test.dart"
DESIGN_SYSTEM_TEST = ROOT / "mobile" / "test" / "design_system_test.dart"
DEMO = ROOT / "tests" / "app" / "demo" / "mobile-minions.py"
DEMO_TEST = ROOT / "mobile" / "test" / "minions_demo_test.dart"

# The same Dart test title spelling the suite uses: test(...) or testWidgets(...).
DART_TEST_NAME = re.compile(r"\btest(?:Widgets)?\('([^']+)'")

# One entry of a traceability Mobile test cell: `mobile/test/file.dart` — "test name".
MOBILE_TEST_ENTRY = re.compile(r'`(?P<path>mobile/test/[^`]+\.dart)`\s+—\s+"(?P<name>[^"]+)"')


def _source(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(ROOT)} does not exist"
    return path.read_text(encoding="utf-8")


def _assert_dart_test_exists(relative: str, name: str) -> None:
    path = ROOT / relative
    assert path.is_file(), f"{relative} does not exist"
    names = set(DART_TEST_NAME.findall(path.read_text(encoding="utf-8")))
    assert name in names, f"{relative} has no test named {name!r}"


def _block(source: str, marker: str) -> str:
    """Return the Dart block from ``marker`` through its balanced closing ``}``."""
    start = source.index(marker)
    body_open = source.index("{", start)
    depth = 0
    for index in range(body_open, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unbalanced block for {marker!r}")


def _method(source: str, signature: str) -> str:
    """Return the Dart block from ``signature`` through its balanced closing ``}``."""
    start = source.index(signature)
    depth = 0
    body_open = -1
    for index in range(start + len(signature), len(source)):
        char = source[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "{" and depth == 0:
            body_open = index
            break
    assert body_open != -1, f"no body for {signature!r}"
    depth = 0
    for index in range(body_open, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unbalanced block for {signature!r}")


def _section(text: str, heading: str) -> str:
    """The body of the ``## <heading>`` section, up to the next level-2 heading."""
    marker = f"## {heading}"
    assert marker in text, f"no {marker} section"
    rest = text.split(marker, 1)[1]
    end = rest.find("\n## ")
    return rest if end == -1 else rest[:end]


def _traceability_mobile_cell(ac_id: str) -> str:
    """The third column of the ``## Traceability`` row whose first cell is *ac_id*."""
    section = _section(_source(SPEC), "Traceability")
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[0] == ac_id:
            return cells[2]
    raise AssertionError(f"the Traceability table has no row for {ac_id}")


def _mobile_tests(ac_id: str, cell: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for part in cell.split(";"):
        match = MOBILE_TEST_ENTRY.fullmatch(part.strip())
        assert match is not None, f"{ac_id}: cannot parse mobile test entry {part.strip()!r}"
        entries.append((match["path"], match["name"]))
    assert entries, f"{ac_id}: names no mobile test"
    return entries


@pytest.mark.parametrize("ac_id", [f"AC-{number}" for number in range(1, 8)])
def test_the_acceptance_criterion_names_a_mobile_test_that_exists(ac_id: str) -> None:
    """Every Dart test the traceability table names for *ac_id* exists."""
    cell = _traceability_mobile_cell(ac_id)
    if cell.strip() in ("-", "—"):
        return
    for relative, name in _mobile_tests(ac_id, cell):
        _assert_dart_test_exists(relative, name)


def test_ac1_status_entry_and_list_rows_are_pinned_by_the_dart_suite() -> None:
    """AC-1: passive Status entry, no fetch on build, list rows in server order."""
    for name in (
        "Status shows Registered minions between Components and Appearance without fetching",
        "tapping the Status card opens the list and fetches once",
        "the list shows rows in server order with id, type, version, state dot and last seen",
        "minionsProvider lists minions in server order and refresh re-fetches",
    ):
        _assert_dart_test_exists("mobile/test/minions_test.dart", name)

    source = _source(STATUS_SCREEN)
    entry = _block(source, "class _MinionsEntry extends StatelessWidget")
    assert "Text('Registered minions'" in entry
    assert "MinionsScreen()" in entry
    assert "ref." not in entry, "the Status entry must not read or watch a provider"
    assert "Provider" not in entry
    assert "watch(" not in entry
    for forbidden in ("listMinions", "getMinion", "minionsProvider"):
        assert forbidden not in source, f"status_screen.dart must not name {forbidden}"

    build = _method(source, "Widget build(BuildContext context, WidgetRef ref)")
    positions = [
        build.index("CortexSectionLabel('Components')"),
        build.index("CortexSectionLabel('Minions')"),
        build.index("const _MinionsEntry()"),
        build.index("CortexSectionLabel('Appearance')"),
    ]
    assert positions == sorted(positions), (
        "the Minions entry must sit after Components and before Appearance"
    )

    tests = _source(MINIONS_TEST)
    start = tests.index(
        "Status shows Registered minions between Components and Appearance without fetching"
    )
    status_test = tests[start : tests.index("testWidgets(", start + 1)]
    assert "expect(api.listMinionsCalls, 0);" in status_test, (
        "the Status test must assert building Status issues no minions request"
    )
    assert "find.text('Registered minions')" in status_test


def test_ac2_detail_rendering_nulls_404_errors_and_refresh_are_pinned() -> None:
    """AC-2: detail fields, null fallbacks, metadata guard, 404 and errors."""
    for name in (
        "tapping a tile opens the detail and calls getMinion with the id",
        "renders state banner, identity, timeline, IP and metadata",
        "null fields fall back to unknown and never, and empty metadata is omitted",
        "a 404 shows Minion not found and Back returns to the list",
        "refresh action and pull-to-refresh reload the detail",
        "a failed refresh keeps the visible minion and shows the error banner",
        "detail shows a spinner until the first answer arrives",
        "minionDetailProvider opens, refreshes, maps 404 and other errors",
    ):
        _assert_dart_test_exists("mobile/test/minions_test.dart", name)

    tests = _source(MINIONS_TEST)
    for status in ("'401':", "'transport':", "'500':"):
        assert status in tests, f"detail error cases miss {status}"
    assert "detail ${entry.key} error shows the message and Try again re-fetches" in tests
    assert "expect(api.requestedMinions, <String>['laptop-minion', 'laptop-minion']);" in tests

    source = _source(MINIONS_SCREEN)
    assert "class MinionDetailScreen extends ConsumerStatefulWidget" in source
    assert "builder: (_) => MinionDetailScreen(minionId: minion.minionId)" in source
    assert "MaterialPageRoute<void>" in source

    not_found = _block(source, "if (detail.notFound)")
    assert "'Minion not found'" in not_found
    assert "'This minion is no longer registered with Cortex.'" in not_found
    assert "'Back to the list'" in not_found
    assert "Navigator.of(context).pop()" in not_found

    error_state = _block(source, "if (detail.error != null)")
    assert "'The minion did not load'" in error_state
    assert "actionLabel: 'Try again'" in error_state
    assert "onAction: _refresh" in error_state

    # Null fallbacks: version, registered date and IP read "unknown"; no heartbeat is "never".
    assert "minion.minionVersion ?? 'unknown'" in source
    assert "minion.registeredAt == null" in source
    assert "minion.lastKnownIp ?? 'unknown'" in source
    assert "minion.lastHeartbeatAt == null ? 'never'" in source
    assert source.count("'unknown'") >= 3

    # Metadata renders only when non-empty (the section label lives inside the guard).
    guard_start = source.index("if (minion.metadata.isNotEmpty)")
    assert source.count("const CortexSectionLabel('Metadata')") == 1
    assert "const CortexSectionLabel('Metadata')" in source[guard_start : guard_start + 600]


def test_ac3_list_states_refresh_and_edge_layout_are_pinned() -> None:
    """AC-3: loading, empty, error, refresh and 320 dp text-scale-2 layouts."""
    for name in (
        "the list shows a spinner while loading and never the empty state",
        "the empty list is honest and Try again re-fetches",
        "app bar refresh and pull-to-refresh both re-fetch",
        "minionsProvider lists minions in server order and refresh re-fetches",
        "long list content fits a 320 dp screen at text scale 2.0",
        "long detail content and metadata fit a 320 dp screen at text scale 2.0",
    ):
        _assert_dart_test_exists("mobile/test/minions_test.dart", name)

    tests = _source(MINIONS_TEST)
    for status in ("'401':", "'transport':", "'500':"):
        assert status in tests, f"list error cases miss {status}"
    assert "list ${entry.key} error shows the message and Try again re-fetches" in tests
    assert "textScale: 2.0" in tests
    assert "Size(320, 640)" in tests

    source = _source(MINIONS_SCREEN)
    assert "'No minions registered'" in source
    assert "'A minion appears here once Cortex has a registration for it. '" in source
    assert "'The minion list did not load'" in source
    assert "minions.isLoading && !minions.hasValue" in source
    assert "CircularProgressIndicator" in source
    assert "RefreshIndicator" in source
    assert "tooltip: 'Refresh minions'" in source
    assert "ref.read(minionsProvider.notifier).refresh()" in source
    assert "actionLabel: 'Try again'" in source
    assert source.count("actionLabel: 'Try again'") >= 2


def test_ac4_read_only_boundary_is_structural() -> None:
    """AC-4: GET-only minion reads, no write path, no new dependency, route or migration."""
    for name in (
        "read-only guard: every minions request is a GET under /admin/minions with no token or config path",
        "CortexApi declares only the two read minion methods and no write minion path",
    ):
        _assert_dart_test_exists("mobile/test/api_client_test.dart", name)
    _assert_dart_test_exists(
        "mobile/test/minions_test.dart", "neither screen renders a write affordance"
    )

    source = _source(CORTEX_API)
    interface = _block(source, "abstract interface class CortexApi")
    minion_methods = set(re.findall(r"\b(\w*[Mm]inion\w*)\s*\(", interface))
    assert minion_methods == {"listMinions", "getMinion"}, (
        f"CortexApi minion methods changed: {sorted(minion_methods)}"
    )

    request_literals = re.findall(
        r"_(?:get|send)Json\(\s*'([^']+)'|_(?:get|send)Json\(\s*'[A-Z]+'\s*,\s*'([^']+)'",
        source,
    )
    flat = [literal for pair in request_literals for literal in pair if literal]
    assert "admin/minions" in flat
    assert "admin/minions/${Uri.encodeComponent(minionId)}" in flat
    for literal in flat:
        assert "/token" not in literal and "/config" not in literal, (
            f"the client builds a write path: {literal!r}"
        )
    assert '"/token"' not in source and '"/config"' not in source

    impl = _block(source, "class HttpCortexApi implements CortexApi")
    list_body = _method(impl, "Future<List<Minion>> listMinions() async")
    detail_body = _method(impl, "Future<Minion> getMinion(String minionId) async")
    assert "_getJson('admin/minions')" in list_body
    assert "_getJson('admin/minions/${Uri.encodeComponent(minionId)}')" in detail_body
    assert "_sendJson(" not in list_body and "_sendJson(" not in detail_body
    assert "_request('POST'" not in list_body and "_request('POST'" not in detail_body

    # No new server route: the shipped route file still exposes the two GETs and
    # the three pre-existing write endpoints, all behind the flat bearer key.
    routes = _source(MINION_ROUTES)
    assert 'router = APIRouter(prefix="/admin/minions", tags=["admin", "minions"])' in routes
    assert routes.count("@router.get(") == 2
    assert routes.count("@router.post(") == 2
    assert routes.count("@router.delete(") == 1
    for handler in ("async def list_minions(", "async def get_minion("):
        assert handler in routes
        section = routes.split(handler, 1)[1].split("@router.", 1)[0]
        assert "Depends(get_api_key)" in section
        assert "Depends(get_db_pool)" in section

    # No new migration: the minions table is still only in 005.
    minion_migrations = sorted(
        path.name
        for path in (ROOT / "migrations").glob("*.sql")
        if "minion" in path.read_text(encoding="utf-8").lower()
    )
    assert minion_migrations == ["005_api_and_minions.sql"], minion_migrations

    # No new dependency: the minions surface adds nothing to pubspec.yaml.
    pubspec = _source(PUBSPEC)
    deps_block = pubspec.split("\ndev_dependencies:", 1)[0].split("dependencies:", 1)[1]
    deps = set(re.findall(r"^\s{2}([a-z_][a-z0-9_]*):", deps_block, re.MULTILINE))
    assert deps == {
        "flutter",
        "http",
        "flutter_riverpod",
        "flutter_secure_storage",
        "shared_preferences",
        "url_launcher",
        "flutter_local_notifications",
        "unifiedpush",
    }, sorted(deps)
    assert "minion" not in deps_block.lower()


def test_ac5_ci_runs_analyze_test_and_release_build_and_named_tests_exist() -> None:
    """AC-5: the mobile CI job analyzes, tests and builds; the named tests exist."""
    workflow = _source(WORKFLOW)
    assert "\n  mobile:\n" in workflow, ".github/workflows/ci.yml has no mobile job"
    mobile_job = workflow.split("\n  mobile:\n", 1)[1].split("\n  build:\n", 1)[0]
    for command in ("flutter analyze", "flutter test", "flutter build apk --release"):
        assert command in mobile_job, f"the mobile CI job does not run `{command}`"

    api_client = _source(API_CLIENT_TEST)
    assert "group('minions', () {" in api_client
    for name in (
        "Minion.fromJson parses a full row and null/missing fields leniently",
        "listMinions GETs /admin/minions with bearer and base path in server order",
        "getMinion GETs /admin/minions/<encoded id> and parses the detail",
        "minion error envelopes become CortexApiException with the server detail",
        "read-only guard: every minions request is a GET under /admin/minions with no token or config path",
        "CortexApi declares only the two read minion methods and no write minion path",
    ):
        _assert_dart_test_exists("mobile/test/api_client_test.dart", name)

    minions = _source(MINIONS_TEST)
    for group in (
        "group('minion providers', () {",
        "group('Status entry and list', () {",
        "group('minion detail', () {",
        "group('edge layout and read-only boundary', () {",
    ):
        assert group in minions, f"minions_test.dart misses {group!r}"

    _assert_dart_test_exists(
        "mobile/test/design_system_test.dart", "no widget file carries a raw construction number"
    )
    _assert_dart_test_exists("mobile/test/design_system_test.dart", "the scanner is able to fail")


def test_ac6_mobile_app_not_done_no_longer_lists_the_minions_surface() -> None:
    """AC-6: the parent spec no longer defers the minions admin surface."""
    section = _section(_source(MOBILE_APP_SPEC), "Not done")
    lowered = section.lower()
    assert "minions admin surface" not in lowered, (
        "docs/specs/mobile-app.md Not done still lists the minions admin surface"
    )
    assert "minions" not in lowered, "docs/specs/mobile-app.md Not done still mentions minions"
    assert "ios" in lowered and "voice" in lowered, (
        "iOS and voice must stay listed as out of scope in Not done"
    )


def test_ac7_demo_covers_all_acceptance_criteria_and_drives_only_the_two_gets() -> None:
    """AC-7: the demo script and demo test cover AC-1..AC-7 on the two GET routes."""
    assert DEMO.is_file(), "tests/app/demo/mobile-minions.py does not exist"
    assert os.access(DEMO, os.X_OK), "tests/app/demo/mobile-minions.py is not executable"
    assert DEMO_TEST.is_file(), "mobile/test/minions_demo_test.dart does not exist"

    script = _source(DEMO)
    match = re.search(r"STEP_TEXT\s*=\s*\{(.*?)\n\}", script, re.DOTALL)
    assert match is not None, "the demo script defines no STEP_TEXT"
    step_body = match.group(1)
    keys = {int(number) for number in re.findall(r"^\s*(\d+):", step_body, re.MULTILINE)}
    assert keys == set(range(1, 8)), f"demo steps cover {sorted(keys)}"
    for number in range(1, 8):
        assert re.search(rf"^\s*{number}:\s*\"[^\"]+\"", step_body, re.MULTILINE), (
            f"demo step {number} has no description"
        )
    for needle in (
        "--root",
        "--out",
        "--transcript-label",
        ".local/state/agentic-workflow/demos/mobile-minions/run.txt",
        "flutter test",
        "test/minions_demo_test.dart",
        "flutter analyze",
        "test/api_client_test.dart",
        "test/minions_test.dart",
        "test/design_system_test.dart",
        "docs/specs/mobile-app.md",
        "AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}",
        "def main(",
    ):
        assert needle in script, f"the demo script misses {needle!r}"
    assert "Not done" in script or "not done" in script

    demo_test = _source(DEMO_TEST)
    for ac_id in ("AC-1", "AC-2", "AC-3", "AC-4", "AC-7"):
        assert f"'{ac_id} —" in demo_test, f"minions_demo_test.dart has no {ac_id} demo test"
    for needle in (
        "HttpCortexApi",
        "MockClient",
        "FakeCortexApi",
        "admin/minions",
        "GET http://10.0.2.2:8000/admin/minions'",
        "GET http://10.0.2.2:8000/admin/minions/laptop-minion'",
        "a%20b%2Fc",
        "request.method == 'GET'",
    ):
        assert needle in demo_test, f"the demo test misses {needle!r}"
    # The demo drives only the two read methods of the real client.
    assert "listMinions()" in demo_test and "getMinion(" in demo_test

    # The demo test names in the spec's Mobile test column exist in the demo test.
    cell = _traceability_mobile_cell("AC-7")
    for relative, name in _mobile_tests("AC-7", cell):
        assert relative == "mobile/test/minions_demo_test.dart"
        _assert_dart_test_exists(relative, name)
