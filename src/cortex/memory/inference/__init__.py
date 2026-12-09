"""Latent-context inference: a small discrete Bayesian network over Memory's facts.

The posterior over `working / commuting / resting / socialising / sleeping` is a
Fact (`FactType.CONTEXT`) with a confidence, not a parallel store. The network
structure is hand-crafted in v1 and lives in `structure.py`; the cells are
learned online where every variable in the cell is observed. Mechanism:
`docs/specs/bayesian-context.md`. Decision: `docs/adr/0026-bayesian-context-inference.md`.

The whole sub-package is private to Memory (ADR-0023): the composition root builds
`ContextInferenceService` and Memory's own `context_provider` calls it from here,
and the one name another module needs — `render_context` — is reached through
`cortex.memory`.
"""

from .models import ContextPosterior
from .render import render_context
from .service import ContextInferenceService

__all__ = ["ContextInferenceService", "ContextPosterior", "render_context"]
