"""Tests for AbductionGate: entailment, necessity and the observation subtraction.

The gate is two engine calls (ADR-0028 § Decision 1): the with-hypothesis chain
must be valid, the without-hypothesis chain must be invalid. Every test drives
the real ``LogicEngine`` — the gate has no semantics of its own.
"""

from __future__ import annotations

from cortex.memory.models import Fact, FactType
from cortex.validation.abduction import AbductionGate
from cortex.validation.logic_engine import LogicEngine, fact_atom, sanitize_value
from cortex.validation.models import Hypothesis
from cortex.validation.service import ConceptValidationService


def make_gate() -> AbductionGate:
    """Build a gate over a real engine, the way the composition root will."""
    return AbductionGate(ConceptValidationService(LogicEngine()))


def make_fact(fact_type: FactType, symbolic_repr: str) -> Fact:
    """Build a Fact with only the fields the engine reads."""
    return Fact(type=fact_type, symbolic_repr=symbolic_repr)


HOME = make_fact(FactType.LOCATION, "location.home")
WORK = make_fact(FactType.LOCATION, "location.work")
WFH = make_fact(FactType.CALENDAR, "calendar.wfh")

# The bridging rule a model proposes: if the user is sick, they are at home.
BRIDGE_HOME = "location('user','home') <= hypothesis('user','user.sick')"
SICK = Hypothesis(
    symbolic_repr="user.sick",
    natural_lang_repr="The user may be unwell",
    proof_chain=(BRIDGE_HOME,),
)


class TestEntailment:
    """The hypothesis must, if true, entail the observation."""

    def test_bridging_rule_derives_the_observation(self):
        """Witness: H -> observation is valid, so the candidate is accepted."""
        verdict = make_gate().judge(HOME, SICK)

        assert verdict.accepted is True
        assert verdict.reason is None

    def test_accepted_chain_ends_in_the_code_built_observation_atom(self):
        """Witness: the conclusion is fact_atom(observation), never a model clause."""
        verdict = make_gate().judge(HOME, SICK)

        assert verdict.proof_chain[-1] == fact_atom(HOME)
        assert verdict.proof_chain == (BRIDGE_HOME, "hypothesis('user','user.sick')", verdict.proof_chain[-1])

    def test_rule_deriving_a_different_atom_is_rejected(self):
        """Witness: a rule for the office does not explain being at home."""
        hypothesis = Hypothesis(
            symbolic_repr="user.sick",
            natural_lang_repr="The user may be unwell",
            proof_chain=("location('user','office') <= hypothesis('user','user.sick')",),
        )

        verdict = make_gate().judge(HOME, hypothesis)

        assert verdict.accepted is False
        assert verdict.reason is not None
        assert "does not follow" in verdict.reason

    def test_rule_without_the_hypothesis_in_its_body_is_rejected(self):
        """Witness: a rule that ignores H cannot prove H entails the observation."""
        hypothesis = Hypothesis(
            symbolic_repr="user.sick",
            natural_lang_repr="The user may be unwell",
            proof_chain=("location('user','home') <= weather('user','rain')",),
        )

        verdict = make_gate().judge(HOME, hypothesis)

        assert verdict.accepted is False
        assert verdict.reason is not None


class TestNecessity:
    """The observation must not follow without the hypothesis."""

    def test_rule_firing_from_the_background_alone_is_redundant(self):
        """Witness: a WFH calendar fact already explains being at home."""
        hypothesis = Hypothesis(
            symbolic_repr="user.sick",
            natural_lang_repr="The user may be unwell",
            proof_chain=("location('user','home') <= calendar('user','wfh')",),
        )

        verdict = make_gate().judge(HOME, hypothesis, background=[WFH])

        assert verdict.accepted is False
        assert verdict.reason is not None
        assert "redundant" in verdict.reason.lower()

    def test_repeated_hypothesis_clause_is_not_a_supporting_axiom(self):
        """Witness: H restated (re-spaced) is filtered, so it cannot prove itself."""
        hypothesis = Hypothesis(
            symbolic_repr="user.sick",
            natural_lang_repr="The user may be unwell",
            proof_chain=(BRIDGE_HOME, "hypothesis('user', 'user.sick')"),
        )

        verdict = make_gate().judge(HOME, hypothesis)

        assert verdict.accepted is True
        assert verdict.proof_chain.count("hypothesis('user','user.sick')") == 1


class TestObservationSubtraction:
    """The observation is the puzzle, not an axiom of its own validation."""

    def test_observation_in_the_background_does_not_change_an_accepted_verdict(self):
        """Witness: loaded as a fact, the observation would make every H redundant."""
        verdict = make_gate().judge(HOME, SICK, background=[HOME, WFH])

        assert verdict.accepted is True
        assert verdict.proof_chain[-1] == fact_atom(HOME)


class TestConflicts:
    """A hypothesis contradicting a loaded functional fact is rejected."""

    def test_observation_conflicting_with_a_loaded_location_is_rejected(self):
        """Witness: background says home, the observation says work."""
        hypothesis = Hypothesis(
            symbolic_repr="user.sick",
            natural_lang_repr="The user may be unwell",
            proof_chain=("location('user','work') <= hypothesis('user','user.sick')",),
        )

        verdict = make_gate().judge(WORK, hypothesis, background=[HOME])

        assert verdict.accepted is False
        assert verdict.reason is not None
        assert "Conflict with loaded fact(s)" in verdict.reason


class TestUnusableInput:
    """A candidate the engine cannot even name is rejected, never crashes."""

    def test_observation_without_an_atom_is_rejected_with_a_reason(self):
        """Witness: an empty Fact has no predicate/value pair to conclude."""
        verdict = make_gate().judge(Fact(), SICK)

        assert verdict.accepted is False
        assert verdict.reason is not None

    def test_empty_slug_is_rejected(self):
        """Witness: no hypothesis atom can be built from an empty symbolic_repr."""
        verdict = make_gate().judge(HOME, Hypothesis(symbolic_repr="", natural_lang_repr="x"))

        assert verdict.accepted is False
        assert verdict.reason is not None


class TestPublicHelpers:
    """The two helpers #217 publishes keep the engine's own resolution."""

    def test_sanitize_value_maps_into_the_pydatalog_character_set(self):
        assert sanitize_value("user.sick") == "user.sick"
        assert sanitize_value("  user sick!  ") == "user_sick_"

    def test_fact_atom_is_the_atom_the_engine_loads(self):
        assert fact_atom(HOME) == "location('user','home')"

    def test_fact_atom_uses_the_fact_type_as_predicate_for_a_dot_repr(self):
        """Witness: the shared resolver keeps the engine's type fallback."""
        fact = make_fact(FactType.ACTIVITY, "location.home")

        assert fact_atom(fact) == "activity('user','home')"

    def test_fact_atom_is_none_for_an_empty_fact(self):
        assert fact_atom(Fact()) is None
