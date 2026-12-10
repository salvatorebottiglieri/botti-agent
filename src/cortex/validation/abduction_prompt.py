"""The prompt: what the model is asked, and the strict-JSON answer it may return.

The system contract and the one user message (:func:`abduction_prompt`), and the
parser that turns the answer into candidates (:func:`parse_hypotheses`): an
unusable body is no candidates, never an exception. The atoms are built by the
gate, so the model never chooses what it is asked to prove
(ADR-0028 § Decision 4).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from cortex.llm.models import ChatMessage, Role
from cortex.memory.models import Fact
from cortex.validation.models import Hypothesis

if TYPE_CHECKING:
    from cortex.memory.inference import ContextPosterior

MAX_HYPOTHESES: Final = 3
"""The most candidates one response may contribute: the gate runs twice each."""

MAX_CONTEXT_FACTS: Final = 20
"""The most background facts the prompt carries, so the prompt stays short."""

MAX_CLAUSES: Final = 20
"""Mirrors the engine's own cap (``logic_engine._MAX_CLAUSES``); a longer chain is cut."""

_SYSTEM_PROMPT = f"""You propose explanations for an observation Cortex cannot yet account for.

Answer with strict JSON and nothing else:
{{"hypotheses": [{{"symbolic_repr": "...", "natural_lang_repr": "...", "proof_chain": ["..."]}}]}}

Rules:
- At most {MAX_HYPOTHESES} hypotheses.
- symbolic_repr is the belief's identity, in the fact-extraction convention `entity.attribute`
  (for example `user.sick`). It is the dedupe key for later confirmation, so it must name the
  hypothesis, not the observation.
- proof_chain is a non-empty list of Datalog rules. Each rule's body must name exactly
  hypothesis('user', <the same symbolic_repr>), and its head must make the observation follow.
- The hypothesis must not be a restatement of the observation: it explains it, it does not repeat it.
- Send no confidence: the stored belief's confidence is not yours to set."""


def _strip_markdown_fence(text: str) -> str:
    """Drop a surrounding ``` fence: providers wrap their JSON in one."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    return text


def _describe(fact: Fact) -> str:
    """One fact as the prompt carries it: its symbolic and natural forms."""
    return f"{fact.symbolic_repr} — {fact.natural_lang_repr}"


def abduction_prompt(
    observation: Fact,
    *,
    background: Sequence[Fact],
    posterior: ContextPosterior | None,
) -> list[ChatMessage]:
    """The messages the model sees: the contract, the observation, the context.

    The background is exactly what the caller injected — the observation is the
    puzzle, not a premise, so it is never repeated — and a posterior is one line
    or no line at all. Pure: no store is read.
    """
    lines = [f"Observation: {_describe(observation)}"]
    if posterior is not None:
        lines.append(f"Inferred state: {posterior.state.value} (P={posterior.confidence:.2f})")

    context = [
        _describe(fact)
        for fact in background
        if fact.id != observation.id
    ][:MAX_CONTEXT_FACTS]
    if context:
        lines.append("Known facts:")
        lines.extend(f"- {line}" for line in context)

    return [
        ChatMessage(role=Role.SYSTEM, content=_SYSTEM_PROMPT),
        ChatMessage(role=Role.USER, content="\n".join(lines)),
    ]


def _parse_hypothesis(item: object) -> Hypothesis | None:
    """One response item as a Hypothesis, or None when it is unusable."""
    if not isinstance(item, dict):
        return None
    symbolic_repr = item.get("symbolic_repr")
    natural_lang_repr = item.get("natural_lang_repr")
    raw_chain = item.get("proof_chain")
    if not isinstance(symbolic_repr, str) or not symbolic_repr.strip():
        return None
    if not isinstance(natural_lang_repr, str) or not natural_lang_repr.strip():
        return None
    if not isinstance(raw_chain, list) or not raw_chain:
        return None
    if not all(isinstance(clause, str) for clause in raw_chain):
        return None
    return Hypothesis(
        symbolic_repr=symbolic_repr.strip(),
        natural_lang_repr=natural_lang_repr.strip(),
        proof_chain=tuple(raw_chain[:MAX_CLAUSES]),
    )


def parse_hypotheses(content: str | None) -> list[Hypothesis]:
    """The model's answer as candidates: strict JSON, capped, never an exception.

    Only ``{"hypotheses": [...]}`` is accepted; a fenced body is unwrapped, an
    unusable item is skipped, the list is cut to ``MAX_HYPOTHESES`` and each
    chain to ``MAX_CLAUSES``. Anything else — ``None``, junk, a wrong shape, a
    decoder that raises — is no candidates.
    """
    if not content:
        return []
    try:
        data = json.loads(_strip_markdown_fence(content))
    except Exception:  # a body that cannot be decoded is no candidates
        return []
    if not isinstance(data, dict):
        return []
    raw_hypotheses = data.get("hypotheses")
    if not isinstance(raw_hypotheses, list):
        return []

    hypotheses: list[Hypothesis] = []
    for item in raw_hypotheses:
        hypothesis = _parse_hypothesis(item)
        if hypothesis is None:
            continue
        hypotheses.append(hypothesis)
        if len(hypotheses) == MAX_HYPOTHESES:
            break
    return hypotheses
