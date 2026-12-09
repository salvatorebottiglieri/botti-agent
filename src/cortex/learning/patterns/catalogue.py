"""Pattern rule catalogues: one `.dl` file is one declarative detector.

The format — header keys, the accepted Datalog subset, and why the catalogue is
data rather than code — is specified in `docs/specs/pattern-detectors.md`; the
decision to keep it in `learning` and reuse the validation `LogicEngine` is
ADR-0024.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cortex.validation.logic_engine import LogicEngine

#: The header keys every catalogue file must carry. There is no default: a rule
#: without a window has no horizon, and one without outputs has no payload.
HEADER_KEYS = frozenset({"name", "description", "window_days", "output"})

RULES_DIRECTORY = Path(__file__).parent / "rules"


class RuleCatalogueError(ValueError):
    """A catalogue file that cannot be trusted as a detector."""


@dataclass(frozen=True)
class PatternRule:
    """One declarative detector.

    ``clause`` is the rule text; ``output`` names its head's leading arguments,
    so the head's remaining arguments are the supporting fact ids. The whole
    clause is checked against the engine's strict grammar when the catalogue
    loads, so a rule is data the engine reads, never code it executes.
    """

    name: str
    description: str
    window_days: int
    output: tuple[str, ...]
    clause: str


def load_catalogue(directory: Path) -> tuple[PatternRule, ...]:
    """Load every ``.dl`` file in ``directory``, in file-name order.

    A malformed file raises instead of being skipped: a detector that silently
    does not exist looks exactly like a pattern that was never there.
    """
    return tuple(_load_file(path) for path in sorted(directory.glob("*.dl")))


def builtin_catalogue() -> tuple[PatternRule, ...]:
    """The catalogue shipped with Cortex (`cortex/learning/patterns/rules/`)."""
    return load_catalogue(RULES_DIRECTORY)


def _load_file(path: Path) -> PatternRule:
    try:
        return _parse_rule(path.stem, path.read_text())
    except RuleCatalogueError as exc:
        raise RuleCatalogueError(f"{path.name}: {exc}") from exc


def _parse_rule(file_stem: str, text: str) -> PatternRule:
    header, clause = _split_header(text)
    name = header.get("name")
    if name != file_stem:
        raise RuleCatalogueError(
            f"name {name!r} does not match the file name {file_stem!r}"
        )
    description = header.get("description", "").strip()
    if not description:
        raise RuleCatalogueError("description is empty")
    window_days = _parse_window(header)
    output = _parse_output(header)
    if not clause:
        raise RuleCatalogueError("the file has no rule clause")
    _validate_clause(name, clause, output)
    return PatternRule(
        name=name,
        description=description,
        window_days=window_days,
        output=output,
        clause=clause,
    )


def _split_header(text: str) -> tuple[dict[str, str], str]:
    """Split the `# key: value` header from the Datalog clause."""
    header: dict[str, str] = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines) and (not lines[index].strip() or lines[index].lstrip().startswith("#")):
        line = lines[index].strip()
        index += 1
        if not line:
            continue
        key, separator, value = line.lstrip("#").strip().partition(":")
        if not separator:
            raise RuleCatalogueError(f"header line has no ':' — {line!r}")
        key = key.strip()
        if key not in HEADER_KEYS:
            raise RuleCatalogueError(f"unknown header key {key!r}")
        if key in header:
            raise RuleCatalogueError(f"duplicate header key {key!r}")
        header[key] = value.strip()
    clause = " ".join(line.strip() for line in lines[index:] if line.strip())
    return header, clause


def _parse_window(header: dict[str, str]) -> int:
    if "window_days" not in header:
        raise RuleCatalogueError("window_days is missing")
    raw = header["window_days"]
    try:
        window_days = int(raw)
    except ValueError as exc:
        raise RuleCatalogueError(f"window_days {raw!r} is not an integer") from exc
    if window_days < 1:
        raise RuleCatalogueError(f"window_days {window_days} is not positive")
    return window_days


def _parse_output(header: dict[str, str]) -> tuple[str, ...]:
    if "output" not in header:
        raise RuleCatalogueError("output is missing")
    output = tuple(part.strip() for part in header["output"].split(",") if part.strip())
    if not output:
        raise RuleCatalogueError("output names no arguments")
    if len(set(output)) != len(output):
        raise RuleCatalogueError(f"output names repeat: {output}")
    return output


def _validate_clause(name: str, clause: str, output: tuple[str, ...]) -> None:
    """Check the clause against the engine's grammar and the head's layout.

    The clause is also loaded by PyDatalog once, over no facts: a rule the engine
    cannot accept is a broken catalogue file, not a scan-time surprise.
    """
    engine = LogicEngine()
    try:
        engine.evaluate_rule([], clause)
        arity = engine.rule_head_arity(clause)
    except ValueError as exc:
        raise RuleCatalogueError(f"{name}: {exc}") from exc
    if arity <= len(output):
        raise RuleCatalogueError(
            f"{name}: the head has {arity} arguments for {len(output)} output "
            "names, leaving no supporting fact ids"
        )
