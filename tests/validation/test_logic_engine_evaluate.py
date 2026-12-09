"""The LogicEngine's general seam: one rule, a batch of ground facts, the answers.

The concept-validation path asks "does this ground conclusion follow?" (ADR-0007);
a pattern detector asks "which bindings make this rule true?". Both are the same
PyDatalog session, so the second one is a method here and not a second engine
(`docs/adr/0024-datalog-pattern-detectors.md`).
"""

from __future__ import annotations

import pytest

from cortex.validation.logic_engine import LogicEngine, ground_atom

PAYMENT_RULE = (
    "recurring_payment(Merchant, Amount, First, Second, Third) <= "
    "payment(Merchant, Amount, '1', First) & "
    "payment(Merchant, Amount, '2', Second) & "
    "payment(Merchant, Amount, '3', Third)"
)


def _payments(merchant: str, amount: str, ids: tuple[str, ...]) -> list[str]:
    """Ground payment atoms: (merchant, amount band, occurrence index, fact id)."""
    return [
        f"payment('{merchant}','{amount}','{index}','{fact_id}')"
        for index, fact_id in enumerate(ids, start=1)
    ]


def test_a_rule_is_evaluated_over_the_given_facts():
    """Three occurrences of one merchant return one binding, in head order."""
    engine = LogicEngine()

    answers = engine.evaluate_rule(
        _payments("netflix", "13.0", ("id-1", "id-2", "id-3")), PAYMENT_RULE
    )

    assert answers == [("netflix", "13.0", "id-1", "id-2", "id-3")]


def test_no_binding_is_returned_when_the_body_does_not_match():
    """Two occurrences are not three: the rule simply has no answer."""
    engine = LogicEngine()

    answers = engine.evaluate_rule(_payments("netflix", "13.0", ("id-1", "id-2")), PAYMENT_RULE)

    assert answers == []


def test_a_rule_outside_the_strict_grammar_is_refused():
    """The catalogue is data: the same grammar that gates LLM proofs gates it.

    ``eval`` is a Python builtin, so the parser refuses it before PyDatalog
    compiles anything — a rule file cannot become code.
    """
    engine = LogicEngine()

    with pytest.raises(ValueError):
        engine.evaluate_rule([], "anything(X) <= eval(X)")


def test_a_fact_that_is_not_ground_is_refused():
    """A program's facts are ground atoms; a variable there is a caller bug."""
    engine = LogicEngine()

    with pytest.raises(ValueError):
        engine.evaluate_rule(["payment(Merchant,'13.0','1','id-1')"], PAYMENT_RULE)


def test_a_head_variable_the_body_cannot_bind_is_refused():
    """A head variable the body never binds is an answer the rule cannot explain."""
    engine = LogicEngine()

    with pytest.raises(ValueError, match="not bound"):
        engine.evaluate_rule([], "target(X, Unbound) <= source(X, 'a')")


def test_the_rule_shape_is_the_head_and_the_body_predicates():
    """The catalogue checks its output names and its projectors against this."""
    engine = LogicEngine()

    shape = engine.rule_shape(PAYMENT_RULE)

    assert (shape.predicate, shape.arity, shape.body_predicates) == (
        "recurring_payment",
        5,
        ("payment",),
    )
    with pytest.raises(ValueError):
        engine.rule_shape("not a rule")


def test_a_program_does_not_see_the_previous_one():
    """Each call is a session: what one query asserted is gone from the next."""
    engine = LogicEngine()

    engine.evaluate_rule(_payments("netflix", "13.0", ("id-1", "id-2", "id-3")), PAYMENT_RULE)
    answers = engine.evaluate_rule([], PAYMENT_RULE)

    assert answers == []


def test_a_projected_atom_survives_arbitrary_fact_text():
    """``ground_atom`` quotes and sanitises, so a fact's text cannot escape a term."""
    engine = LogicEngine()
    rule = "named(Value, Id) <= fact(Value, Id)"
    atom = ground_atom("fact", "Netflix B.V.'s office", "id-1")

    answers = engine.evaluate_rule([atom], rule)

    assert answers == [("Netflix_B.V._s_office", "id-1")]


def test_an_atom_with_an_unsafe_predicate_is_refused():
    """The predicate is the one part of an atom PyDatalog executes."""
    with pytest.raises(ValueError):
        ground_atom("eval", "anything")
