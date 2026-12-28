"""The mobile offline cache and stream resume contract, pinned from the Dart tests.

Traceability for the app invariants N-11..N-17 names one Dart test per row in
``docs/specs/mobile-offline-resume.md``; the Dart suite is the behaviour test of
the client, and this module checks that the tests the traceability table names
actually exist in the real ``mobile/test/*.dart`` files, that the Dart source
that implements each invariant still carries the pinned lines, and that CI runs
the mobile suite and builds the release APK.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
HISTORY_CACHE = ROOT / "mobile" / "lib" / "src" / "storage" / "history_cache.dart"
PROVIDERS = ROOT / "mobile" / "lib" / "src" / "state" / "providers.dart"
CHAT_CONTROLLER = ROOT / "mobile" / "lib" / "src" / "state" / "chat_controller.dart"
CHAT_STATE = ROOT / "mobile" / "lib" / "src" / "state" / "chat_state.dart"

# The same Dart test title spelling the suite uses: test(...) or testWidgets(...).
DART_TEST_NAME = re.compile(r"\btest(?:Widgets)?\('([^']+)'")


def _assert_dart_test_exists(relative: str, name: str) -> None:
    path = ROOT / relative
    assert path.is_file(), f"{relative} does not exist"
    names = set(DART_TEST_NAME.findall(path.read_text(encoding="utf-8")))
    assert name in names, f"{relative} has no test named {name!r}"


def _source(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(ROOT)} does not exist"
    return path.read_text(encoding="utf-8")


def _method(source: str, signature: str) -> str:
    """Return the Dart block from ``signature`` through its balanced closing ``}``.

    The body opening brace is found at parenthesis depth zero, so a signature
    with a named-parameter group (``{required ...}``) still resolves to its body.
    """
    start = source.index(signature)
    if signature.rstrip().endswith("{"):
        body_open = start + len(signature.rstrip()) - 1
    else:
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


def test_cache_never_contains_the_token() -> None:
    """N-11: the history cache holds no token value and no auth header."""
    _assert_dart_test_exists(
        "mobile/test/history_cache_test.dart", "cache never contains the token"
    )
    source = _source(HISTORY_CACHE)
    cached_history = _method(source, "class CachedHistory")
    to_json = _method(cached_history, "Map<String, Object?> toJson()")
    keys = re.findall(r"^      '([^']+)':", to_json, re.MULTILINE)
    assert keys == ["version", "baseUrl", "cachedAt", "sessions", "turns"], keys
    lowered = to_json.lower()
    for forbidden in ("token", "authorization", "credential", "auth"):
        assert forbidden not in lowered, f"CachedHistory.toJson contains {forbidden!r}"


def test_unpair_clears_the_cache() -> None:
    """N-12: unpair removes every saved-history key with the pairing."""
    _assert_dart_test_exists("mobile/test/history_cache_test.dart", "unpair clears the cache")
    unpair = _method(_source(PROVIDERS), "Future<void> unpair()")
    assert "_store.clear()" in unpair
    assert "historyCacheProvider).clear()" in unpair


def test_other_server_cache_is_ignored_and_corrupt_is_discarded() -> None:
    """N-13: another pairing's cache is never rendered and corrupt JSON is dropped."""
    _assert_dart_test_exists(
        "mobile/test/history_cache_test.dart",
        "other server cache is ignored and corrupt is discarded",
    )
    source = _source(HISTORY_CACHE)
    from_json = _method(source, "static CachedHistory? fromJson")
    assert "version != CortexCache.schemaVersion" in source
    assert "storedBaseUrl != baseUrl" in source
    assert "if (version is! int || version != CortexCache.schemaVersion) return null;" in from_json
    assert "if (storedBaseUrl is! String || storedBaseUrl != baseUrl) return null;" in from_json
    assert re.search(r"\}\s*catch\s*\([^)]*\)\s*\{\s*return null;", from_json), (
        "CachedHistory.fromJson does not return null on caught malformed input"
    )


def test_reconnect_resumes_and_never_resends() -> None:
    """N-14: reconnect calls the resume route and never resends the user message."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "reconnect resumes and never resends",
    )
    resume = _method(_source(CHAT_CONTROLLER), "Future<void> resumeTurn()")
    assert "_api" in resume
    assert ".resumeTurn(" in resume
    assert "turnId: serverTurnId" in resume
    assert "after: turn.lastSeq" in resume
    assert "streamChat(" not in resume
    assert "createSession(" not in resume


def test_no_resumable_turn_reconciles_from_history() -> None:
    """N-15: a refused resume drops the unconfirmed tail and uses server history."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "no_resumable_turn reconciles from history",
    )
    source = _source(CHAT_CONTROLLER)
    assert "_interruptedNote = 'Interrupted — the server no longer holds this turn'" in source
    on_error = _method(source, "void _onError(String turnId, Object error)")
    assert "_reconcile(turnId, markIncomplete: true)" in on_error
    resumed_branch = _method(on_error, "if (_resumedTurnIds.contains(turnId))")
    assert "isUnauthorized" not in resumed_branch, (
        "the 401 special case must stay deleted from the resumed error branch"
    )
    from_server = _method(source, "Future<bool> _reconcileFromServer")
    merged = _method(source, "List<Turn> _mergeReconciledTurns")
    assert "status: TurnStatus.incomplete" in from_server
    assert "status: TurnStatus.incomplete" in merged


def test_stale_state_is_marked_and_reconciled() -> None:
    """N-16: cached state is marked stale until a server answer replaces it."""
    _assert_dart_test_exists(
        "mobile/test/history_cache_test.dart",
        "stale state is marked and reconciled",
    )
    open_session = _method(
        _source(CHAT_CONTROLLER), "Future<void> openSession(String sessionId)"
    )
    cached_branch = _method(open_session, "if (hasCached)")
    assert "stale: true" in cached_branch
    assert "cachedAt: cached.cachedAt" in cached_branch
    assert "ChatState.fromConversation(conversation)" in open_session


def test_resuming_moves_on_the_first_replayed_frame() -> None:
    """N-17: resuming is named until the first replayed frame moves it on."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "resuming moves on the first replayed frame",
    )
    status_enum = _method(_source(CHAT_STATE), "enum TurnStatus")
    assert re.search(r"^\s*resuming[,;]", status_enum, re.MULTILINE), (
        "enum TurnStatus does not list resuming"
    )
    on_frame = _method(_source(CHAT_CONTROLLER), "void _onFrame(String turnId, TurnFrame frame)")
    assert "turn.status == TurnStatus.resuming" in on_frame
    assert "event is! TurnDoneEvent" in on_frame
    assert "event is! TurnErrorEvent" in on_frame
    assert "turn.copyWith(status: TurnStatus.streaming, thinking: false)" in on_frame


def test_question_cards_survive_resume_and_app_resume_fires_once() -> None:
    """AC-11: answered cards survive a resume and app resume fires the attempt once."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "an answered ask card survives a resume",
    )
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "app resume attempts the resume once",
    )


def test_ci_runs_flutter_analyze_test_and_release_build() -> None:
    """The mobile CI job analyzes, tests and builds the release APK."""
    workflow = WORKFLOW.read_text(encoding="utf-8")
    for command in ("flutter analyze", "flutter test", "flutter build apk --release"):
        assert command in workflow, f".github/workflows/ci.yml does not run `{command}`"
