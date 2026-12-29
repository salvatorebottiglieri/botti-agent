"""Reconstructed history tool cards (#279), pinned across the Python server and the Dart client.

The feature spans two languages: ``MessageResponse`` gains the already-stored ``tool_call_id``
and the Flutter client rebuilds ``ToolPart`` cards from stored ``tool_calls`` / ``tool_result``
rows.  The app's own suites in ``mobile/test/`` run under the ``mobile`` CI job's ``flutter
test``, which the workflow harness's ``check_traceability.py`` guard cannot resolve from Python
nodeids.  This module therefore reads the spec's ``## Traceability`` table and asserts every
Dart test named there exists in the named file, pins the mobile CI commands, checks the server
route tests and the six system invariants N-1..N-6 against the real sources.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MOBILE = ROOT / "mobile"
LIB = MOBILE / "lib"
SPEC = ROOT / "docs" / "specs" / "mobile-history-tool-cards.md"
MOBILE_APP_SPEC = ROOT / "docs" / "specs" / "mobile-app.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
MODELS = LIB / "src" / "api" / "models.dart"
CHAT_STATE = LIB / "src" / "state" / "chat_state.dart"
CHAT_CONTROLLER = LIB / "src" / "state" / "chat_controller.dart"
HISTORY_CACHE = LIB / "src" / "state" / "history_cache.dart"
TURN_VIEW = LIB / "src" / "ui" / "chat" / "turn_view.dart"
PUBSPEC = MOBILE / "pubspec.yaml"
SCHEMAS = ROOT / "src" / "cortex" / "api" / "schemas.py"
ROUTES = ROOT / "src" / "cortex" / "api" / "routes" / "sessions.py"
ROUTE_TEST = ROOT / "tests" / "unit" / "api" / "test_sessions_routes.py"
MIGRATIONS = ROOT / "migrations"
HISTORY_TEST = MOBILE / "test" / "history_tool_cards_test.dart"
API_CLIENT_TEST = MOBILE / "test" / "api_client_test.dart"
HISTORY_CACHE_TEST = MOBILE / "test" / "history_cache_test.dart"
DEMO_TEST = MOBILE / "test" / "history_tool_cards_demo_test.dart"

#: The dependency set shipped before #279; the feature adds no dependency.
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

#: The session routes as shipped; #279 adds no route.
EXPECTED_SESSION_ROUTES = [
    ("get", ""),
    ("post", ""),
    ("get", "/{session_id}"),
    ("post", "/{session_id}/messages"),
    ("post", "/{session_id}/end"),
    ("get", "/{session_id}/pending-consent"),
    ("post", "/{session_id}/resume"),
]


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
    heading = re.search(r"^## Traceability\s*$", text, re.MULTILINE)
    assert heading is not None, "docs/specs/mobile-history-tool-cards.md has no ## Traceability"
    section = re.split(r"\n## ", text[heading.end() :], maxsplit=1)[0]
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
    heading = re.search(r"^### System invariants\s*$", text, re.MULTILINE)
    assert heading is not None, "docs/specs/mobile-history-tool-cards.md has no ### System invariants"
    section = re.split(r"\n#{1,3} ", text[heading.end() :], maxsplit=1)[0]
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
    stripped = cell.strip()
    if stripped in ("-", "—"):
        return []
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
    entries = _mobile_test_entries(ac_id, rows[ac_id]["mobile"])
    if ac_id == "AC-1":
        assert entries == [], "AC-1 is pinned by the server route test, not a Dart test"
        return
    assert entries, f"{ac_id}: names no mobile test"
    for relative, name in entries:
        path = ROOT / relative
        assert path.is_file(), f"{ac_id}: {relative} does not exist"
        names = _dart_test_names(_read(path))
        assert name in names, f"{ac_id}: {relative} has no test named {name!r}"


def _assert_named_dart_tests(path: Path, names: tuple[str, ...]) -> None:
    present = _dart_test_names(_read(path))
    for name in names:
        assert name in present, f"{path.name} has no test named {name!r}"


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


@pytest.mark.parametrize("ac_id", [f"AC-{n}" for n in range(1, 9)])
def test_the_acceptance_criterion_names_a_mobile_test_that_exists(ac_id: str) -> None:
    """Every Dart test the spec names for *ac_id* exists, and CI runs the suite."""
    _assert_mobile_tests_exist_for(ac_id)
    _assert_mobile_checks()


# ─── AC-1: the server projection and its route tests ────────────────────────


def test_server_route_tests_pin_tool_call_id_and_tool_calls() -> None:
    """AC-1: the route tests exist and the real schema/route map the stored field."""
    tree = ast.parse(_read(ROUTE_TEST))
    classes = {
        node.name: {child.name for child in node.body if isinstance(child, ast.FunctionDef)}
        for node in tree.body
        if isinstance(node, ast.ClassDef)
    }
    methods = classes.get("TestSessionMessageToolFields", set())
    for name in (
        "test_get_session_exposes_tool_call_id_and_tool_calls",
        "test_create_message_response_maps_tool_call_id",
    ):
        assert name in methods, f"test_sessions_routes.py lacks {name}"

    schema = _read(SCHEMAS)
    message_response = schema.split("class MessageResponse", 1)[1].split("\nclass ", 1)[0]
    assert "tool_call_id: str | None = None" in message_response
    assert "tool_calls: list[dict[str, Any]] | None = None" in message_response

    routes = _read(ROUTES)
    assert "tool_call_id=m.tool_call_id," in routes
    assert "tool_call_id=msg.tool_call_id," in routes
    assert "tool_calls=m.tool_calls," in routes


# ─── Invariant N-2: grouping per user turn, no tool_result text bubble ──────


def test_invariant_n2_groups_per_user_turn_without_tool_result_text() -> None:
    """N-2: one Turn per user message, following rows attach, tool_result is never text."""
    _assert_invariant_row("N-2", "test_invariant_n2_groups_per_user_turn_without_tool_result_text")

    source = _read(CHAT_STATE)
    chat_state = _dart_class(source, "ChatState")
    from_conv = _dart_body(chat_state, r"static\s+ChatState\s+fromConversation\s*\([^)]*\)")
    builder = _dart_class(source, "_HistoryTurnBuilder")
    flush = _dart_body(builder, r"void\s+flush\s*\([^)]*\)")
    add_text = _dart_body(builder, r"void\s+addText\s*\([^)]*\)")

    # A user row starts the turn; every following non-user row attaches to it.
    assert "if (message.isUser) {" in from_conv
    assert "builder.startTurn('history-${message.id}', message.content);" in from_conv
    assert "if (!builder.hasTurn) {" in from_conv
    assert "builder.startTurn('history-${message.id}', '');" in from_conv
    assert "if (message.role != 'assistant') continue;" in from_conv

    # Tool results resolve cards and continue before any text branch.
    assert "if (message.isToolResult) {" in from_conv
    assert from_conv.index("if (message.isToolResult) {") < from_conv.index(
        "builder.resolve(message);"
    )
    assert from_conv.index("builder.resolve(message);") < from_conv.index(
        "if (message.role != 'assistant') continue;"
    )
    assert from_conv.index("builder.resolve(message);") < from_conv.index(
        "builder.addText(message);"
    )
    assert "if (calls.isNotEmpty) builder.addCalls(message, calls);" in from_conv
    assert "if (message.content.isEmpty) continue;" in from_conv

    # Empty turns are never emitted: flush keeps a turn only when it has a user or parts.
    assert "final keep = _userMessage.isNotEmpty || _parts.isNotEmpty;" in flush
    assert "if (keep) {" in flush
    assert "if (!_hasTurn) return;" in flush

    # The resolver only replaces ToolParts and never creates a TextPart.
    resolver = _dart_body(
        builder, r"static\s+void\s+_resolveHistoryToolResult\s*\([^)]*\)"
    )
    assert "ToolPart(" in resolver
    assert "TextPart" not in resolver
    assert "if (index < 0) return;" in resolver

    # Assistant text is the only branch that appends a TextPart.
    assert builder.count("_parts.add(TextPart(") == 1
    assert "_parts.add(TextPart(id: 'history-${message.id}', text: split.answer));" in add_text

    _assert_named_dart_tests(
        HISTORY_TEST,
        (
            "groups a user turn with tool cards, results and the answer into one turn",
            "groups several user turns and matches cards only inside their own turn",
            "ignores empty assistant rows and never emits an empty turn",
            "starts a synthetic empty-user turn for a non-user row before any user",
        ),
    )
    _assert_named_dart_tests(DEMO_TEST, ("AC-3 — reopened history groups messages per user turn with no plain tool_result text",))


# ─── Invariant N-3: matching by call id, success/error, legacy/orphans ──────


def test_invariant_n3_tool_cards_match_by_call_id_and_success_error() -> None:
    """N-3: one card per call, matched by call id, Error: prefix maps to failure."""
    _assert_invariant_row("N-3", "test_invariant_n3_tool_cards_match_by_call_id_and_success_error")

    source = _read(CHAT_STATE)
    assert "const String _errorPrefix = 'Error: ';" in source
    tool_part = _dart_class(source, "ToolPart")
    assert "final Map<String, Object?>? arguments;" in tool_part
    assert "this.success," in tool_part and "this.output," in tool_part and "this.error," in tool_part
    assert "arguments: arguments," in _dart_body(tool_part, r"ToolPart\s+resolvedWith\s*\([^)]*\)")

    chat_state = _dart_class(source, "ChatState")
    from_conv = _dart_body(chat_state, r"static\s+ChatState\s+fromConversation\s*\([^)]*\)")
    builder = _dart_class(source, "_HistoryTurnBuilder")
    add_calls = _dart_body(builder, r"void\s+addCalls\s*\([^)]*\)")
    assert "if (calls.isNotEmpty) builder.addCalls(message, calls);" in from_conv
    for fragment in (
        "for (var i = 0; i < calls.length; i++) {",
        "final call = calls[i];",
        "final key = call.id.isNotEmpty ? call.id : '$i';",
        "id: 'history-${message.id}-tool-$key',",
        "toolName: call.name,",
        "toolCallId: call.id,",
        "startedAt: startedAt,",
        "arguments: call.arguments,",
    ):
        assert fragment in add_calls, f"addCalls misses {fragment!r}"

    resolver = _dart_body(
        builder, r"static\s+void\s+_resolveHistoryToolResult\s*\([^)]*\)"
    )
    for fragment in (
        "final callId = message.toolCallId;",
        "final byId = callId != null && callId.isNotEmpty;",
        "final index = parts.indexWhere(",
        "part is ToolPart &&",
        "!part.resolved &&",
        "(!byId || part.toolCallId == callId),",
        "final failed = content.startsWith(_errorPrefix);",
        "success: !failed,",
        "output: failed ? null : content,",
        "error: failed ? content.substring(_errorPrefix.length) : null,",
        "arguments: part.arguments,",
    ):
        assert fragment in resolver, f"_resolveHistoryToolResult misses {fragment!r}"
    # Unmatched calls stay unresolved: the constructor leaves success null unless resolved.
    assert "if (index < 0) return;" in resolver

    _assert_named_dart_tests(
        HISTORY_TEST,
        (
            "groups a user turn with tool cards, results and the answer into one turn",
            "infers success from content, preserves an empty output and strips only Error: ",
            "preserves arguments and ids, falling back to call index and epoch time",
            "matches results to calls by tool_call_id even when results arrive out of order",
            "pairs legacy results without tool_call_id with the next unresolved card in order",
            "drops an orphan result with an unknown call id and a legacy result with no card",
            "leaves an unmatched call unresolved without inventing an outcome",
        ),
    )
    _assert_named_dart_tests(
        DEMO_TEST,
        (
            "AC-4 — stored tool calls become success and failure ToolCard cards",
            "AC-5 — legacy id-less results, orphans and unmatched calls reconstruct safely",
        ),
    )


# ─── Invariant N-4: final answer and reasoning vs tool output ───────────────


def test_invariant_n4_final_answer_and_reasoning_keep_tool_output_out() -> None:
    """N-4: ThinkText splits reasoning from the answer; answerMarkdown is TextParts only."""
    _assert_invariant_row(
        "N-4", "test_invariant_n4_final_answer_and_reasoning_keep_tool_output_out"
    )

    source = _read(CHAT_STATE)
    builder = _dart_class(source, "_HistoryTurnBuilder")
    add_text = _dart_body(builder, r"void\s+addText\s*\([^)]*\)")
    flush = _dart_body(builder, r"void\s+flush\s*\([^)]*\)")
    for fragment in (
        "final split = ThinkText.split(message.content);",
        "if (split.reasoning.isNotEmpty) {",
        "_reasoning = _reasoning.isEmpty ? split.reasoning : '$_reasoning\\n${split.reasoning}';",
        "if (split.answer.trim().isEmpty) return;",
        "_parts.add(TextPart(id: 'history-${message.id}', text: split.answer));",
    ):
        assert fragment in add_text, f"addText misses {fragment!r}"
    assert "reasoning: _reasoning," in flush

    turn = _dart_class(source, "Turn")
    answer = _normalize_whitespace(_dart_body(turn, r"String\s+get\s+answerMarkdown\s*"))
    assert ".whereType<TextPart>()" in answer
    assert ".map((part) => part.text)" in answer
    assert ".join('\\n')" in answer
    assert "ToolPart" not in answer and "reasoning" not in answer

    turn_view = _read(TURN_VIEW)
    assert "markdownToPlainText(turn.answerMarkdown)" in turn_view

    _assert_named_dart_tests(
        HISTORY_TEST,
        (
            "splits ThinkText reasoning from the answer and keeps tool output out of it",
            "appends consecutive assistant text to one TextPart and joins reasoning with newlines",
            "ignores empty assistant rows and never emits an empty turn",
            "read aloud on a reopened tool turn speaks only the answer",
        ),
    )
    _assert_named_dart_tests(
        DEMO_TEST,
        ("AC-6 — final answer and reasoning stay out of tool output on read-aloud",),
    )


# ─── Invariant N-5: lossless cache and one reconstruction path ──────────────


def test_invariant_n5_arguments_round_trip_and_reconcile_no_duplicates() -> None:
    """N-5: arguments round-trip through the cache; both controller paths rebuild history."""
    _assert_invariant_row(
        "N-5", "test_invariant_n5_arguments_round_trip_and_reconcile_no_duplicates"
    )

    cache = _read(HISTORY_CACHE)
    assert "'arguments': part.arguments," in cache
    assert "arguments: stringKeyedMap(map['arguments'])," in cache
    assert "_argumentsFromJson" not in cache

    models = _read(MODELS)
    decode = _dart_body(models, r"Map<String,\s*Object\?>\?\s+stringKeyedMap\s*\([^)]*\)")
    assert "if (value is! Map) return null;" in decode
    assert "if (key is String) result[key] = entry.value;" in decode
    assert "return result;" in decode

    controller = _read(CHAT_CONTROLLER)
    assert controller.count("ChatState.fromConversation(conversation)") == 2
    controller_class = _dart_class(controller, "ChatController")
    open_session = _dart_body(controller_class, r"Future<void>\s+openSession\s*\([^)]*\)")
    assert "ChatState.fromConversation(conversation)" in open_session
    reconcile = _dart_body(controller_class, r"Future<bool>\s+_reconcileFromServer\s*\([^)]*\)")
    assert "ChatState.fromConversation(conversation)" in reconcile

    _assert_named_dart_tests(
        HISTORY_TEST,
        (
            "round-trips reconstructed tool card arguments through the history cache",
            "cached open then server truth keeps one tool card per call",
            "reconcile after a cut turn keeps one tool card per call",
        ),
    )
    _assert_named_dart_tests(
        HISTORY_CACHE_TEST,
        ("tool part arguments round-trip through the cache codec",),
    )
    _assert_named_dart_tests(
        DEMO_TEST,
        (
            "AC-7 — arguments survive the history cache and reconcile keeps one card per call",
        ),
    )


# ─── Invariant N-6: lenient models, no new dependency/route/migration ───────


def test_invariant_n6_missing_tool_fields_are_lenient() -> None:
    """N-6: missing/malformed tool fields default; no new package, route or migration."""
    _assert_invariant_row("N-6", "test_invariant_n6_missing_tool_fields_are_lenient")

    models = _read(MODELS)
    assert "Map<String, Object?>? stringKeyedMap(Object? value) {" in models
    shared_map = _dart_body(models, r"Map<String,\s*Object\?>\?\s+stringKeyedMap\s*\([^)]*\)")
    assert "if (value is! Map) return null;" in shared_map
    assert "if (key is String) result[key] = entry.value;" in shared_map

    arguments_helper = _dart_body(
        models, r"Map<String,\s*Object\?>\s+_arguments\s*\([^)]*\)"
    )
    for fragment in (
        "if (decoded is String) {",
        "try {",
        "decoded = jsonDecode(decoded);",
        "} catch (_) {",
        "return <String, Object?>{};",
        "return stringKeyedMap(decoded) ?? <String, Object?>{};",
    ):
        assert fragment in arguments_helper, f"_arguments misses {fragment!r}"

    tool_calls_helper = _dart_body(models, r"List<ToolCall>\s+_toolCalls\s*\([^)]*\)")
    for fragment in (
        "if (value is! List) return const <ToolCall>[];",
        "if (entry is Map) calls.add(ToolCall.fromJson(stringKeyedMap(entry)!));",
        "return List<ToolCall>.unmodifiable(calls);",
    ):
        assert fragment in tool_calls_helper, f"_toolCalls misses {fragment!r}"

    tool_call = _dart_class(models, "ToolCall")
    from_json = _dart_body(tool_call, r"factory\s+ToolCall\.fromJson\s*\([^)]*\)")
    assert "id: _str(json['id'])," in from_json
    assert "name: _str(json['name'])," in from_json
    assert "arguments: _arguments(json['arguments'])," in from_json

    chat_message = _dart_class(models, "ChatMessage")
    message_from_json = _dart_body(chat_message, r"factory\s+ChatMessage\.fromJson\s*\([^)]*\)")
    assert "toolCalls: _toolCalls(json['tool_calls'])," in message_from_json
    assert "toolCallId: _strOrNull(json['tool_call_id'])," in message_from_json
    assert "this.toolCalls = const <ToolCall>[]," in chat_message
    assert "this.toolCallId," in chat_message

    _assert_named_dart_tests(
        API_CLIENT_TEST,
        (
            "ChatMessage.fromJson parses tool_calls into ToolCall and keeps tool_call_id",
            "ChatMessage.fromJson is lenient when tool fields are missing or malformed",
            "ToolCall.fromJson decodes object-string arguments and falls back to an empty map",
        ),
    )
    _assert_named_dart_tests(
        DEMO_TEST,
        ("AC-2 — ChatMessage and ToolCall parse tool fields leniently",),
    )


# ─── AC-8: docs current truth and additive-only scope ───────────────────────


def test_docs_state_reopened_history_reconstructs_tool_cards() -> None:
    """AC-8: docs/specs/mobile-app.md states the reopened-history tool-card truth."""
    text = _read(MOBILE_APP_SPEC)
    normalized = _normalize_whitespace(text)
    assert "history carries no tool events" not in text.lower()
    assert "A reopened session applies the same split to the stored messages" not in normalized
    for fragment in (
        "reconstructs the same turn shape from the stored rows",
        "ChatState.fromConversation",
        "`tool_call_id`",
        "never renders as a plain text bubble",
        "history_tool_cards_test.dart",
        "history_tool_cards_demo_test.dart",
    ):
        assert _normalize_whitespace(fragment) in normalized, f"mobile-app.md misses {fragment!r}"


def test_no_new_dependency_route_or_migration() -> None:
    """AC-8/N-6: #279 adds no package, no session route and no migration."""
    pubspec = yaml.safe_load(_read(PUBSPEC))
    assert set(pubspec["dependencies"]) - {"flutter"} == EXPECTED_DEPS
    assert set(pubspec.get("dev_dependencies", {})) - {"flutter_test"} == EXPECTED_DEV_DEPS

    routes_source = _read(ROUTES)
    routes = [
        (method.lower(), path)
        for method, path in re.findall(
            r'@router\.(get|post|put|patch|delete)\(\s*"([^"]*)"', routes_source
        )
    ]
    assert routes == EXPECTED_SESSION_ROUTES, f"session routes are {routes}"

    migrations = sorted(path.name for path in MIGRATIONS.glob("*.sql"))
    tool_call_migrations = [name for name in migrations if "tool_call" in name]
    assert tool_call_migrations == ["006_message_tool_call_id.sql"], tool_call_migrations
    assert not any("history_tool" in name or "tool_cards" in name for name in migrations)
    sql = _read(MIGRATIONS / "006_message_tool_call_id.sql")
    assert "ALTER TABLE messages ADD COLUMN IF NOT EXISTS tool_call_id VARCHAR(255);" in sql

    _assert_named_dart_tests(
        DEMO_TEST,
        ("AC-8 — docs state the reconstruction and the route plus contract suites exist",),
    )
