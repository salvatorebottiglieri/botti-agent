"""The one prompt line a posterior earns.

A prompt line is budget: the state and its confidence, nothing else. A missing
posterior renders nothing at all rather than an empty message.
"""

from __future__ import annotations

from .models import ContextPosterior


def render_context(posterior: ContextPosterior | None) -> str | None:
    """`Inferred state: sleeping (P=0.70)`, or `None` when there is no posterior."""
    if posterior is None:
        return None
    return f"Inferred state: {posterior.state.value} (P={posterior.confidence:.2f})"
