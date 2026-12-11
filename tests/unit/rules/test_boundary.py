"""The rules boundary laws (#233): the vocabulary is the bottom, the seam names it.

Law 1: ``cortex.rules.models`` imports no other ``cortex.rules`` submodule — the
vocabulary is the floor of the package, so everything else may import it and it
imports nothing back.
Law 2: ``cortex.rules.interfaces`` names no implementation submodule, type-only
or not. A ``TYPE_CHECKING`` import is invisible to the runtime and still an edge
in the static map, so a type the seam needs must live in the vocabulary.
Law 3: the door publishes exactly ``RuleService``, ``render_rules`` and
``enqueue_turn``; a boundary move is not allowed to change the public surface.

Each law is read off the source with ``ast``, so the test fails on the shape of
the module, not on whether an import happens to run.
"""

from __future__ import annotations

import ast
from pathlib import Path

import cortex.rules

ROOT = Path(__file__).parents[3]
RULES = ROOT / "src" / "cortex" / "rules"
MODELS = RULES / "models.py"
INTERFACES = RULES / "interfaces.py"

PACKAGE = "cortex.rules"
DOOR = ["RuleService", "render_rules", "enqueue_turn"]


def _named_rules_modules(source: Path) -> set[str]:
    """Every ``cortex.rules`` module the file's imports name, at any depth.

    The whole tree is walked, so an import inside ``if TYPE_CHECKING:`` or a
    function body counts exactly like a top-level one. Relative imports are
    resolved against ``cortex.rules`` because that is where both files live.
    """
    named: set[str] = set()
    for node in ast.walk(ast.parse(source.read_text())):
        if isinstance(node, ast.Import):
            named.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = f"{PACKAGE}.{module}" if module else PACKAGE
            if module == PACKAGE:
                named.update(f"{PACKAGE}.{alias.name}" for alias in node.names)
            else:
                named.add(module)
    return {name for name in named if name == PACKAGE or name.startswith(f"{PACKAGE}.")}


def test_the_vocabulary_imports_no_submodule() -> None:
    """The vocabulary is the bottom of the package: it names nothing below it."""
    named = _named_rules_modules(MODELS)
    assert named == set(), f"models.py names a cortex.rules module: {sorted(named)}"


def test_the_seam_names_no_implementation_submodule() -> None:
    """The seam names the vocabulary and nothing else, type-only included."""
    vocabulary = {f"{PACKAGE}.models"}
    named = _named_rules_modules(INTERFACES)
    assert named == vocabulary, (
        f"interfaces.py names an implementation submodule: "
        f"{sorted(named - vocabulary)}"
    )


def test_the_door_publishes_the_same_names() -> None:
    """A boundary move does not move the door."""
    assert cortex.rules.__all__ == DOOR
