"""The mobile offline cache and stream resume contract, pinned from the Dart tests.

Traceability for the app invariants N-11..N-17 names one Dart test per row in
``docs/specs/mobile-offline-resume.md``; the Dart suite is the behaviour test of
the client, and this module checks that the tests the traceability table names
actually exist in the real ``mobile/test/*.dart`` files, and that CI runs the
mobile suite and builds the release APK.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"

# The same Dart test title spelling the suite uses: test(...) or testWidgets(...).
DART_TEST_NAME = re.compile(r"\btest(?:Widgets)?\('([^']+)'")


def _assert_dart_test_exists(relative: str, name: str) -> None:
    path = ROOT / relative
    assert path.is_file(), f"{relative} does not exist"
    names = set(DART_TEST_NAME.findall(path.read_text(encoding="utf-8")))
    assert name in names, f"{relative} has no test named {name!r}"


def test_cache_never_contains_the_token() -> None:
    """N-11: the history cache holds no token value and no auth header."""
    _assert_dart_test_exists("mobile/test/history_cache_test.dart", "cache never contains the token")


def test_unpair_clears_the_cache() -> None:
    """N-12: unpair removes every saved-history key with the pairing."""
    _assert_dart_test_exists("mobile/test/history_cache_test.dart", "unpair clears the cache")


def test_other_server_cache_is_ignored_and_corrupt_is_discarded() -> None:
    """N-13: another pairing's cache is never rendered and corrupt JSON is dropped."""
    _assert_dart_test_exists(
        "mobile/test/history_cache_test.dart",
        "other server cache is ignored and corrupt is discarded",
    )


def test_reconnect_resumes_and_never_resends() -> None:
    """N-14: reconnect calls the resume route and never resends the user message."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "reconnect resumes and never resends",
    )


def test_no_resumable_turn_reconciles_from_history() -> None:
    """N-15: a refused resume drops the unconfirmed tail and uses server history."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "no_resumable_turn reconciles from history",
    )


def test_stale_state_is_marked_and_reconciled() -> None:
    """N-16: cached state is marked stale until a server answer replaces it."""
    _assert_dart_test_exists(
        "mobile/test/history_cache_test.dart",
        "stale state is marked and reconciled",
    )


def test_resuming_moves_on_the_first_replayed_frame() -> None:
    """N-17: resuming is named until the first replayed frame moves it on."""
    _assert_dart_test_exists(
        "mobile/test/chat_turn_test.dart",
        "resuming moves on the first replayed frame",
    )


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
