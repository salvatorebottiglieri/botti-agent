"""Symbolic pattern detectors: the rule catalogue and the loop that evaluates it.

The catalogue is data (`rules/*.dl`), the loop is one code path for every rule,
and the engine is the same PyDatalog session the concept validator uses. See
`docs/specs/datalog-detectors.md` and ADR-0025.

Not to be confused with ``cortex.rules``: those are the *learned* rules (ADR-0020),
prescriptions scored by their uses. These are declarative detectors over facts.
"""

from cortex.learning.patterns.catalogue import (
    PatternRule,
    RuleCatalogueError,
    builtin_catalogue,
    load_catalogue,
)
from cortex.learning.patterns.detector import PatternDetector, PatternMatch
from cortex.learning.patterns.projection import PROJECTED_FACT_TYPES

__all__ = [
    "PROJECTED_FACT_TYPES",
    "PatternDetector",
    "PatternMatch",
    "PatternRule",
    "RuleCatalogueError",
    "builtin_catalogue",
    "load_catalogue",
]
