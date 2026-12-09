"""Rule catalogues are data: a `.dl` file is a pattern, and adding one adds a pattern.

The format is specified in `docs/specs/datalog-detectors.md`; the decision to put
it in `learning` rather than in `cortex.rules` is ADR-0024.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cortex.learning.patterns import (
    PatternRule,
    RuleCatalogueError,
    builtin_catalogue,
    load_catalogue,
)

HEADER = """\
# name: two_payments
# description: The same merchant charges twice in the window.
# window_days: 45
# output: merchant, amount_band
"""

CLAUSE = """\
two_payments(Merchant, Amount, First, Second) <=
    payment(Merchant, Amount, 1, First) &
    payment(Merchant, Amount, 2, Second)
"""


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / f"{name}.dl"
    path.write_text(text)
    return path


def test_the_shipped_catalogue_loads_its_rules():
    """The built-in catalogue is the two detectors this slice ships."""
    rules = builtin_catalogue()

    assert [(rule.name, rule.window_days, rule.output) for rule in rules] == [
        ("recurring_payment", 90, ("merchant", "amount_band")),
        ("routine_place", 30, ("place",)),
    ]


def test_a_catalogue_file_is_one_rule(tmp_path: Path):
    """The header carries the window and the output names; the rest is Datalog."""
    _write(tmp_path, "two_payments", HEADER + CLAUSE)

    (rule,) = load_catalogue(tmp_path)

    assert isinstance(rule, PatternRule)
    assert (rule.name, rule.window_days, rule.output) == (
        "two_payments",
        45,
        ("merchant", "amount_band"),
    )
    assert rule.description == "The same merchant charges twice in the window."
    assert rule.clause.startswith("two_payments(")


def test_a_file_name_and_its_rule_name_must_agree(tmp_path: Path):
    """The name is how a pattern is looked up: two spellings would be two rules."""
    _write(tmp_path, "elsewhere", HEADER + CLAUSE)

    with pytest.raises(RuleCatalogueError, match="name"):
        load_catalogue(tmp_path)


def test_a_missing_window_is_refused(tmp_path: Path):
    """A rule without a window has no horizon, and would read the whole store."""
    header = HEADER.replace("# window_days: 45\n", "")

    _write(tmp_path, "two_payments", header + CLAUSE)

    with pytest.raises(RuleCatalogueError, match="window_days"):
        load_catalogue(tmp_path)


def test_an_unknown_header_key_is_refused(tmp_path: Path):
    """A typo in ``window_days`` must fail loudly, not default."""
    header = HEADER.replace("# window_days: 45", "# window_days: 45\n# windw: 7")

    _write(tmp_path, "two_payments", header + CLAUSE)

    with pytest.raises(RuleCatalogueError, match="windw"):
        load_catalogue(tmp_path)


def test_a_rule_outside_the_strict_grammar_is_refused(tmp_path: Path):
    """A catalogue is not Python: a builtin predicate is not Datalog here."""
    clause = "two_payments(Merchant, Amount, First, Second) <= eval(Merchant)"

    _write(tmp_path, "two_payments", HEADER + clause)

    with pytest.raises(RuleCatalogueError, match="two_payments"):
        load_catalogue(tmp_path)


def test_a_head_layout_without_room_for_a_fact_id_is_refused(tmp_path: Path):
    """A rule that cannot cite a fact is not explainable, so it is not a detector."""
    header = HEADER.replace("# output: merchant, amount", "# output: merchant, amount, first, second")
    clause = (
        "two_payments(Merchant, Amount, First, Second) <= "
        "payment(Merchant, Amount, 1, First) & payment(Merchant, Amount, 2, Second)"
    )

    _write(tmp_path, "two_payments", header + clause)

    with pytest.raises(RuleCatalogueError, match="supporting fact ids"):
        load_catalogue(tmp_path)


def test_a_body_predicate_no_projector_emits_is_refused(tmp_path: Path):
    """A rule over a predicate nothing projects would load, never fire and never say so."""
    clause = (
        "two_payments(Merchant, Amount, First, Second) <= "
        "payments(Merchant, Amount, 1, First) & payments(Merchant, Amount, 2, Second)"
    )

    _write(tmp_path, "two_payments", HEADER + clause)

    with pytest.raises(RuleCatalogueError, match="no projector emits payments"):
        load_catalogue(tmp_path)


def test_a_head_variable_the_body_cannot_bind_is_refused(tmp_path: Path):
    """The engine binds head variables from the body; one it cannot bind is a bug."""
    clause = (
        "two_payments(Merchant, Amount, First, Second) <= "
        "payment(Merchant, Amount, 1, First)"
    )

    _write(tmp_path, "two_payments", HEADER + clause)

    with pytest.raises(RuleCatalogueError, match="not bound"):
        load_catalogue(tmp_path)
