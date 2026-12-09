"""The one prompt line a posterior earns (#210).

A prompt line is budget: the renderer adds the state and its confidence and
nothing else, and a missing posterior adds no message at all.
"""

from __future__ import annotations

from cortex.memory.inference.models import ContextPosterior, ContextState
from cortex.memory.inference.render import render_context


def _posterior(*, sleeping: float = 0.70) -> ContextPosterior:
    return ContextPosterior(
        state=ContextState.SLEEPING,
        distribution={
            ContextState.WORKING: 0.10,
            ContextState.COMMUTING: 0.05,
            ContextState.RESTING: 0.10,
            ContextState.SOCIALISING: 0.05,
            ContextState.SLEEPING: sleeping,
        },
        evidence={"location": "home", "part_of_day": "night"},
    )


def test_none_renders_nothing() -> None:
    """No posterior, no line — not an empty string the prompt would carry."""
    assert render_context(None) is None


def test_a_posterior_renders_the_state_and_its_confidence_to_two_decimals() -> None:
    assert render_context(_posterior()) == "Inferred state: sleeping (P=0.70)"


def test_the_line_carries_nothing_but_the_state_and_the_confidence() -> None:
    """Witness: a renderer that dumps the distribution spends prompt budget twice."""
    line = render_context(_posterior())

    assert line is not None
    assert "\n" not in line
    assert "distribution" not in line
    assert "evidence" not in line
    assert "home" not in line
