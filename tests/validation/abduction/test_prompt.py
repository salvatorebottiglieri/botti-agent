"""Tests for the prompt the model sees and the answer it may return (#218).

Both functions are pure (ADR-0028 § Decision 4): no I/O, no engine, no store. The
prompt is everything the model sees, so a fact outside the injected background
never reaches it; the parser is everything its answer becomes, so a malformed
body is no candidates and never an exception.
"""

from __future__ import annotations

import json

import pytest

from cortex.memory.inference import ContextPosterior
from cortex.memory.inference.models import ContextState
from cortex.memory.models import Fact, FactType
from cortex.validation import MAX_HYPOTHESES, abduction_prompt, parse_hypotheses
from cortex.validation.abduction_prompt import MAX_CLAUSES, MAX_CONTEXT_FACTS
from cortex.validation.models import Hypothesis

HOME = Fact(
    type=FactType.LOCATION,
    symbolic_repr="location.home",
    natural_lang_repr="The user is at home",
)
WORK = Fact(
    type=FactType.LOCATION,
    symbolic_repr="location.work",
    natural_lang_repr="The user is at work",
)
WFH = Fact(
    type=FactType.CALENDAR,
    symbolic_repr="calendar.wfh",
    natural_lang_repr="The user works from home today",
)
POSTERIOR = ContextPosterior(
    state=ContextState.WORKING,
    distribution={ContextState.WORKING: 0.72, ContextState.RESTING: 0.28},
)


def prompt_texts(facts: list[Fact], posterior: ContextPosterior | None) -> tuple[str, str]:
    """The system and user contents, in that order."""
    messages = abduction_prompt(HOME, background=facts, posterior=posterior)
    return messages[0].content or "", messages[1].content or ""


class TestPrompt:
    """What the model sees: the observation, the posterior, the injected facts."""

    def test_prompt_has_one_system_message_and_one_user_message(self):
        """Witness: the contract and the data never share a message."""
        messages = abduction_prompt(HOME, background=[], posterior=None)

        assert [message.role for message in messages] == ["system", "user"]

    def test_user_message_names_the_observation_in_both_forms(self):
        """Witness: the model reads the observation's symbolic and natural forms."""
        _, user = prompt_texts([], None)

        assert HOME.natural_lang_repr in user
        assert HOME.symbolic_repr in user

    def test_system_message_states_the_hypothesis_atom_convention(self):
        """Witness: the body names hypothesis('user', <same slug>), exactly."""
        system, _ = prompt_texts([], None)

        assert "hypothesis('user', " in system
        assert "entity.attribute" in system
        assert '"proof_chain"' in system

    def test_no_posterior_means_no_p_line(self):
        """Witness: absence of a posterior removes the line, not just its value."""
        system, user = prompt_texts([], None)

        assert "P=" not in system
        assert "P=" not in user

    def test_posterior_is_exactly_one_p_line(self):
        """Witness: the winning state and its probability appear once."""
        system, user = prompt_texts([], POSTERIOR)

        assert "P=" not in system
        assert user.count("P=") == 1
        assert "working" in user
        assert "0.72" in user

    def test_background_facts_appear_symbolically_and_naturally(self):
        """Witness: the model can name a related fact as a bridging premise."""
        _, user = prompt_texts([WORK, WFH], None)

        assert WORK.symbolic_repr in user
        assert WORK.natural_lang_repr in user
        assert WFH.symbolic_repr in user

    def test_a_fact_outside_the_injected_background_never_appears(self):
        """Witness: the prompt is built from the argument, not from a store."""
        _, user = prompt_texts([WORK], None)

        assert WORK.symbolic_repr in user
        assert WFH.symbolic_repr not in user
        assert WFH.natural_lang_repr not in user

    def test_the_observation_is_not_repeated_in_the_background(self):
        """Witness: the observation is the puzzle, not a premise of its own prompt."""
        _, user = prompt_texts([HOME, WORK], None)

        assert user.count(HOME.symbolic_repr) == 1

    def test_background_is_capped_to_max_context_facts(self):
        """Witness: a huge background cannot grow the prompt without a bound."""
        facts = [
            Fact(
                type=FactType.CUSTOM,
                symbolic_repr=f"custom.fact{index}",
                natural_lang_repr=f"Fact number {index}",
            )
            for index in range(MAX_CONTEXT_FACTS + 5)
        ]

        _, user = prompt_texts(facts, None)

        assert sum(1 for index in range(MAX_CONTEXT_FACTS) if f"custom.fact{index}" in user) == (
            MAX_CONTEXT_FACTS
        )
        assert f"custom.fact{MAX_CONTEXT_FACTS}" not in user


def response(*hypotheses: object) -> str:
    """A provider body carrying exactly these candidate objects."""
    return json.dumps({"hypotheses": list(hypotheses)})


CANDIDATE = {
    "symbolic_repr": "user.sick",
    "natural_lang_repr": "The user may be unwell",
    "proof_chain": ["location('user','home') <= hypothesis('user','user.sick')"],
}


class TestParseHypotheses:
    """What the answer may become: strict JSON, capped, never an exception."""

    def test_a_well_formed_body_parses(self):
        """Witness: the contract's own shape becomes one Hypothesis."""
        hypotheses = parse_hypotheses(response(CANDIDATE))

        assert hypotheses == [
            Hypothesis(
                symbolic_repr="user.sick",
                natural_lang_repr="The user may be unwell",
                proof_chain=("location('user','home') <= hypothesis('user','user.sick')",),
            )
        ]

    def test_a_fenced_body_parses(self):
        """Witness: a provider that wraps its JSON in ``` still answers."""
        fenced = f"```json\n{response(CANDIDATE)}\n```"

        assert parse_hypotheses(fenced) == parse_hypotheses(response(CANDIDATE))

    @pytest.mark.parametrize(
        "content",
        [
            None,
            "",
            "not json",
            '{"hypotheses": "x"}',
            '{"hypotheses": [1]}',
            '[1, 2]',
            '{"hypotheses": [{"symbolic_repr": 1, "natural_lang_repr": "x", "proof_chain": ["r"]}]}',
            '{"hypotheses": [{"symbolic_repr": "user.sick", "natural_lang_repr": 2, "proof_chain": ["r"]}]}',
            '{"hypotheses": [{"symbolic_repr": "user.sick", "natural_lang_repr": "x", "proof_chain": []}]}',
            '{"hypotheses": [{"symbolic_repr": "user.sick", "natural_lang_repr": "x", "proof_chain": [1]}]}',
            '{"hypotheses": [{"symbolic_repr": "", "natural_lang_repr": "x", "proof_chain": ["r"]}]}',
            '{"hypotheses": [{"symbolic_repr": "user.sick", "natural_lang_repr": "x"}]}',
        ],
    )
    def test_unusable_bodies_yield_no_candidates(self, content: str | None):
        """Witness: every malformed shape is [] rather than an exception."""
        assert parse_hypotheses(content) == []

    def test_more_hypotheses_than_the_cap_are_cut(self):
        """Witness: seven candidates become at most MAX_HYPOTHESES."""
        candidates = [{**CANDIDATE, "symbolic_repr": f"user.sick{index}"} for index in range(7)]

        hypotheses = parse_hypotheses(response(*candidates))

        assert len(hypotheses) == MAX_HYPOTHESES
        assert [hypothesis.symbolic_repr for hypothesis in hypotheses] == [
            "user.sick0",
            "user.sick1",
            "user.sick2",
        ]

    def test_unusable_items_are_skipped_not_fatal(self):
        """Witness: one bad candidate does not cost the good ones."""
        hypotheses = parse_hypotheses(response(CANDIDATE, 7, {**CANDIDATE, "proof_chain": []}))

        assert len(hypotheses) == 1

    def test_an_over_long_proof_chain_is_truncated_to_the_engine_cap(self):
        """Witness: the parser never builds a chain the engine would refuse."""
        rules = [f"location('user','home') <= hypothesis('user','user.sick') /* {i} */" for i in range(MAX_CLAUSES + 5)]

        hypotheses = parse_hypotheses(response({**CANDIDATE, "proof_chain": rules}))

        assert len(hypotheses) == 1
        assert hypotheses[0].proof_chain == tuple(rules[:MAX_CLAUSES])

    def test_a_raising_json_decoder_yields_no_candidates(self, monkeypatch: pytest.MonkeyPatch):
        """Witness: even a decoder that raises cannot break the pass."""

        def raise_always(*args: object, **kwargs: object) -> object:
            raise RuntimeError("decoder exploded")

        # The parser reads ``json.loads`` off the module object, and
        # ``cortex.validation.abduction_prompt`` is rebound to the exported
        # function by the door, so the module is patched through ``json``.
        monkeypatch.setattr(json, "loads", raise_always)

        assert parse_hypotheses("{}") == []
