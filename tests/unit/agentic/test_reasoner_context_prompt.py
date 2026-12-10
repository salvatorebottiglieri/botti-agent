"""The inferred-state line of the Reasoner's system prompt (issue #210).

`MemoryContext.context` reaches the prompt only through `render_context`, right
after the ambient block: one line, or none at all.
"""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

from cortex.agentic.models import Context
from cortex.agentic.reasoner import Reasoner
from cortex.memory.inference.models import ContextPosterior, ContextState
from cortex.shared.bundle import AmbientContext, MemoryContext


def _reasoner() -> Reasoner:
    return Reasoner(llm_client=MagicMock(), tool_registry=MagicMock())


def _system_texts(messages) -> list[str]:
    return [message.content for message in messages if message.role.value == "system"]


def _posterior() -> ContextPosterior:
    return ContextPosterior(
        state=ContextState.SLEEPING,
        distribution={
            ContextState.WORKING: 0.10,
            ContextState.COMMUTING: 0.05,
            ContextState.RESTING: 0.10,
            ContextState.SOCIALISING: 0.05,
            ContextState.SLEEPING: 0.70,
        },
    )


class TestInferredStateLine:
    def test_the_posterior_reaches_the_prompt_as_one_line(self):
        """Witness: a bundle field nothing renders is a field the model never sees."""
        context = Context(session_id=uuid4(), memory=MemoryContext(context=_posterior()))

        system_texts = _system_texts(_reasoner()._build_prompt(context))

        assert "Inferred state: sleeping (P=0.70)" in system_texts

    def test_no_posterior_means_no_line(self):
        """An absent posterior must not add an empty system message."""
        context = Context(session_id=uuid4(), memory=MemoryContext())

        system_texts = _system_texts(_reasoner()._build_prompt(context))

        assert not any("Inferred state" in text for text in system_texts)

    def test_the_line_follows_the_ambient_block(self):
        """Witness: the inferred state reads as the reading of the raw evidence
        above it, so it must not sit before the ambient line."""
        context = Context(
            session_id=uuid4(),
            memory=MemoryContext(
                ambient=AmbientContext(time_of_day="night", location="home"),
                context=_posterior(),
            ),
        )

        system_texts = _system_texts(_reasoner()._build_prompt(context))

        ambient_index = next(i for i, text in enumerate(system_texts) if text.startswith("Context:"))
        inferred_index = next(
            i for i, text in enumerate(system_texts) if text.startswith("Inferred state:")
        )
        assert inferred_index == ambient_index + 1
