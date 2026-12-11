#!/usr/bin/env python3
"""system_map — derive the layered system map, and fail when it no longer matches the code.

The map is one generated document, ``docs/models/README.md`` (D-052 §4: a
projection from the front matter and the facts, with a ``--check`` that fails
when it is stale). Nothing is written by hand: the levels come from the code's
compositional dependencies, and the stale check is a byte comparison.

The level rule: a module that imports no other module of the repository is 0;
every other module is ``1 + the highest level among its dependencies``. A
strongly connected component is collapsed to one node (so the rule stays total)
and reported as a ``cycle`` finding: the map still draws, and the defect is
visible in the document whether or not the caller refuses it.

Facts are language-agnostic: ``--facts FILE`` accepts the ``model-facts/1``
contract (see ``guards/model_facts_python.py``); otherwise
``<root>/docs/models/facts.json`` is read when present, else the Python adapter
over ``--root``. A repository with no facts is reported as **no code facts**: it
is not a system with nothing in it.

    python3 guards/system_map.py [--root DIR] [--facts FILE] [--out PATH]
                                 [--check | --write] [--strict] [--strict-cycles]

``--check`` (the default) recomputes the document and exits 1 when it is missing
or differs. ``--write`` regenerates it. Exit codes: 0 = consistent; 1 = stale or
missing document, or (with ``--strict``) no code facts; 2 = usage or read error;
3 = a cycle, and only under ``--strict-cycles``. A cycle is the code's defect, not
a stale index: the document records it as a finding and plain ``--check`` is green
on a byte-current file, while a caller that gates on the graph asks for the third
code (#228, so that "the index is stale" and "the repo has a cycle" are different
failures for a CI gate).

The resolution rule is the map's only source of edges (#228): an absolute import
resolves against the package roots and is external otherwise, a relative one
through the importing module's own package — `resolve_import` is its one home.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Loaded by path (the tests, the app), the sibling modules are not importable.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import check_model  # noqa: E402

OUT = Path("docs") / "models" / "README.md"
DOCUMENT = "docs/models/README.md"
SCHEMA = "model-facts/1"


class FactsError(Exception):
    """An explicitly named facts file cannot be read, or is not ``model-facts/1``."""


@dataclass(frozen=True)
class Model:
    """One feature model: its slug, declared area and the (element, code) rows of `## Elements`."""

    slug: str
    area: str | None
    elements: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Finding:
    kind: str
    message: str


@dataclass(frozen=True)
class FactsIndex:
    """The look-ups the deriver needs from `model-facts/1`: the module ids, the package
    roots they imply (the `sys.path` entries), and the two symbol indexes."""

    ids: frozenset[str]
    roots: tuple[str, ...]         # the `sys.path` entries: `src`, `guards`, `app`, ...
    symbols: dict[str, str]        # symbol id -> module id
    by_name: dict[str, tuple[str, ...]]   # symbol name -> symbol ids


@dataclass(frozen=True)
class Module:
    id: str
    level: int
    deps: tuple[str, ...]
    role: str                      # core | isolated | ""
    component: int


@dataclass(frozen=True)
class Feature:
    slug: str
    area: str | None
    level: int | None
    elements: tuple[str, ...]      # module ids


@dataclass(frozen=True)
class Map:
    modules: tuple[Module, ...]
    features: tuple[Feature, ...]
    findings: tuple[Finding, ...]
    facts_source: str
    facts_count: int
    system_count: int
    isolated_count: int
    cycles: int


# --- facts -------------------------------------------------------------------------------------

def load_facts(root: Path, facts_path: Path | None = None) -> tuple[dict | None, str]:
    """(facts, source). An explicit ``--facts`` that cannot be read raises `FactsError`;
    an absent auto-detected facts file or an empty adapter falls back to "no code facts"."""
    if facts_path is not None:
        try:
            facts = json.loads(Path(facts_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise FactsError(f"{facts_path}: cannot be read as model-facts/1 ({error})") from error
        return _facts_contract(facts, str(facts_path)), f"facts file {Path(facts_path).name}"

    default = Path(root) / "docs" / "models" / "facts.json"
    if default.is_file():
        try:
            facts = json.loads(default.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise FactsError(f"{default}: cannot be read as model-facts/1 ({error})") from error
        return _facts_contract(facts, str(default)), "facts file facts.json"

    try:
        from model_facts_python import extract
    except ImportError as error:
        raise FactsError(f"python adapter unavailable: {error}") from error
    facts = extract(Path(root))
    if not facts.get("modules"):
        return None, "no Python sources"
    return facts, "python adapter"


def _facts_contract(facts: object, source: str) -> dict:
    """A dict with a `modules` list, and the `model-facts/1` schema when it names one:
    anything else is a read error (exit 2), never a traceback or an empty map."""
    if not isinstance(facts, dict) or not isinstance(facts.get("modules"), list):
        raise FactsError(f"{source}: not model-facts/1 (a JSON object with a modules list)")
    schema = facts.get("schema")
    if schema is not None and schema != SCHEMA:
        raise FactsError(f"{source}: schema {schema!r}, expected {SCHEMA!r}")
    return facts


def package_roots(ids: frozenset[str]) -> tuple[str, ...]:
    """The directories that act as a ``sys.path`` entry, derived from the module ids.

    A dotted prefix of an id is a root when it is **not** itself a module id (there is no
    ``__init__``) and its own parent is not a module id either: ``src`` in a src layout,
    ``guards``, ``app``, ``laptop-minion.src``. A directory that is not a package but sits
    *inside* a package (``src.cortex.db.migrations``) is not on ``sys.path`` and is not a
    root. Sorted, so the candidates are tried in a stable order."""
    prefixes = {".".join(module.split(".")[:cut])
                for module in ids for cut in range(1, len(module.split(".")))}
    return tuple(sorted(prefix for prefix in prefixes
                        if prefix not in ids and prefix.rpartition(".")[0] not in ids))


def index_facts(facts: dict) -> FactsIndex:
    ids = frozenset(str(item.get("id")) for item in facts.get("modules") or [])
    symbols: dict[str, str] = {}
    by_name: dict[str, list[str]] = {}
    for item in facts.get("symbols") or []:
        symbol_id = str(item.get("id"))
        module = str(item.get("module") or "")
        symbols[symbol_id] = module
        by_name.setdefault(str(item.get("name")), []).append(symbol_id)
    return FactsIndex(ids, package_roots(ids), symbols,
                      {name: tuple(found) for name, found in by_name.items()})


def resolve_import(module: str, name: str, ids: frozenset[str],
                   roots: tuple[str, ...]) -> str | None:
    """Join a raw import to a repo module id. None = external.

    A **relative** import (leading dots) resolves through the importing module's own package
    and its ancestors, deepest first: the dots are the syntax. A module file is not a
    package, so its own id matches nothing and the walk lands on its parent; a package
    matches at its own id. The unique id ending in ``.<name>`` is the last resort.

    An **absolute** import resolves against the package roots (``<root>.<name>``) and the
    bare name (the repository root is itself a `sys.path` entry), then it is external. The
    importer's ancestors are deliberately not consulted (#228): prefixing them turns
    `import logging` in `src/cortex/logging/setup.py` into the enclosing package, and the map
    reports a cycle the code does not have. Neither is the suffix fallback: a name no root
    explains is external, not "the one module with that tail"."""
    dots = len(name) - len(name.lstrip("."))
    rest = name[dots:]
    if not rest:
        return None
    parts = module.split(".")
    if dots:
        # One package per dot, from the importer's own: a package (`__init__`) is its own
        # level, a module file is one shorter. The ids answer which one this is, and the
        # list keeps descending as the fallback (`..x` from the adapter's `from . import x`).
        package = any(mid.startswith(module + ".") for mid in ids)
        start = max(len(parts) - dots + (1 if package else 0), 1)
        candidates = [".".join(parts[:cut]) + "." + rest for cut in range(start, 0, -1)]
    else:
        candidates = [rest] + [prefix + "." + rest for prefix in roots]
    for candidate in candidates:
        if candidate in ids:
            return candidate
    if not dots:
        return None
    suffixes = sorted(mid for mid in ids if mid.endswith("." + rest))
    if len(suffixes) == 1:
        return suffixes[0]
    return None


def resolved_graph(facts: dict, index: FactsIndex) -> dict[str, tuple[str, ...]]:
    graph: dict[str, tuple[str, ...]] = {}
    for item in facts.get("modules") or []:
        module = str(item.get("id"))
        deps = set()
        for name in item.get("imports") or []:
            target = resolve_import(module, str(name), index.ids, index.roots)
            if target is not None and target != module:
                deps.add(target)
        graph[module] = tuple(sorted(deps))
    return graph


def condense(graph: dict[str, tuple[str, ...]]) -> tuple[tuple[tuple[str, ...], ...], dict[str, int]]:
    """Tarjan over the graph, iteratively (no recursion limit). Components are ordered by
    their smallest member, so the output is stable; the second value maps a module to its
    component index."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[tuple[str, ...]] = []
    counter = 0

    for start in sorted(graph):
        if start in index:
            continue
        work: list[tuple[str, int]] = [(start, 0)]
        while work:
            node, position = work.pop()
            if position == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            deps = graph.get(node, ())
            descended = False
            while position < len(deps):
                child = deps[position]
                position += 1
                if child not in index:
                    work.append((node, position))
                    work.append((child, 0))
                    descended = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if descended:
                continue
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(tuple(sorted(component)))
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])

    components.sort(key=lambda component: component[0])
    component_of = {member: number for number, component in enumerate(components)
                    for member in component}
    return tuple(components), component_of


def levels(graph: dict[str, tuple[str, ...]], components: tuple[tuple[str, ...], ...],
           component_of: dict[str, int]) -> dict[str, int]:
    """0 for a component with no outgoing edge, otherwise 1 + max of its targets."""
    dependency_of: dict[int, tuple[int, ...]] = {}
    for number, component in enumerate(components):
        targets = set()
        for member in component:
            for dep in graph.get(member, ()):
                other = component_of[dep]
                if other != number:
                    targets.add(other)
        dependency_of[number] = tuple(sorted(targets))

    component_level: dict[int, int] = {}
    for start in range(len(components)):
        if start in component_level:
            continue
        pending: list[tuple[int, bool]] = [(start, False)]
        while pending:
            number, expanded = pending.pop()
            if number in component_level:
                continue
            if not expanded:
                pending.append((number, True))
                for dep in reversed(dependency_of[number]):
                    if dep not in component_level:
                        pending.append((dep, False))
                continue
            targets = dependency_of[number]
            component_level[number] = 0 if not targets else 1 + max(
                component_level[dep] for dep in targets)

    level = {member: component_level[number]
             for number, component in enumerate(components) for member in component}
    return level


def module_of(code: str, index: FactsIndex) -> str | None:
    """A `## Elements` Code as a module: a module id (or its dotted prefix), a symbol id,
    or a symbol name that is unique in the repository."""
    code = code.strip().strip("`").strip()
    if not code:
        return None
    if code in index.ids:
        return code
    parts = code.split(".")
    for cut in range(len(parts), 0, -1):
        candidate = ".".join(parts[:cut])
        if candidate in index.ids:
            return candidate
    if code in index.symbols:
        return index.symbols[code]
    names = index.by_name.get(code, ())
    if len(names) == 1:
        return index.symbols.get(names[0])
    return None


# --- models and features -----------------------------------------------------------------------

def _elements(section: str) -> list[tuple[str, str]]:
    """The non-external rows of an `## Elements` table as (element id, Code)."""
    header, rows = check_model.parse_table(section)
    lowered = [cell.lower() for cell in header]
    if "code" not in lowered:
        return []
    code_at = lowered.index("code")
    kind_at = lowered.index("kind") if "kind" in lowered else None
    found: list[tuple[str, str]] = []
    for row in rows:
        if len(row) <= code_at:
            continue
        if kind_at is not None and kind_at < len(row) and row[kind_at].lower() == "external":
            continue
        found.append((row[0] if row else "", row[code_at]))
    return found


def read_models(root: Path) -> tuple[list[Model], list[Finding]]:
    """Every `docs/models/*.md` except the generated README; an unreadable one is a finding."""
    models: list[Model] = []
    findings: list[Finding] = []
    directory = Path(root) / "docs" / "models"
    try:
        paths = sorted(directory.glob("*.md"))
    except OSError:
        return models, findings
    for path in paths:
        if path.name == "README.md":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            findings.append(Finding("unreadable-model",
                                    f"{path}: cannot be read ({error}); its feature has no level"))
            continue
        front, _error = check_model.parse_front_matter(text)
        area = str(front.get("area") or "").strip() or None
        models.append(Model(path.stem, area, tuple(_elements(
            check_model.split_sections(text).get("elements", "")))))
    return models, findings


def place_features(models: list[Model], level_of: dict[str, int],
                   index: FactsIndex) -> tuple[list[Feature], list[Finding]]:
    """A feature sits at the highest level among the modules its `## Elements` resolve to;
    no resolved module is `unknown`, never a guessed 0."""
    features: list[Feature] = []
    findings: list[Finding] = []
    for model in models:
        modules: list[str] = []
        unresolved = False
        for element_id, code in model.elements:
            module = module_of(code, index)
            if module is None:
                unresolved = True
                findings.append(Finding(
                    "unresolved-element",
                    f"{model.slug}: element {element_id!r} ({code}) resolves to no module of "
                    "this repository; its level is not guessed"))
            elif module not in modules:
                modules.append(module)
        if not model.elements:
            findings.append(Finding(
                "no-elements",
                f"{model.slug}: no `## Elements` row names code (all external, or none)"))
        if model.area is None:
            findings.append(Finding("no-area",
                                    f"{model.slug}: no `area:` in the model front matter"))
        level = (None if unresolved or not modules
                 else max(level_of.get(module, 0) for module in modules))
        features.append(Feature(model.slug, model.area, level, tuple(sorted(modules))))
    features.sort(key=lambda feature: feature.slug)
    return features, findings


def build_map(root: Path, facts: dict, source: str) -> Map:
    index = index_facts(facts)
    graph = resolved_graph(facts, index)
    components, component_of = condense(graph)
    level_of = levels(graph, components, component_of)
    # Only an import from ANOTHER component makes a level-0 module core; a cycle's
    # internal edges do not, and an isolated module no one imports is not core.
    incoming = {dep for module, deps in graph.items() for dep in deps
                if component_of[dep] != component_of[module]}

    modules: list[Module] = []
    for module in sorted(graph, key=lambda item: (level_of[item], item)):
        role = ""
        if level_of[module] == 0:
            if graph[module]:
                role = ""                      # a level-0 cycle: not core, not isolated
            elif module in incoming:
                role = "core"
            else:
                role = "isolated"
        modules.append(Module(module, level_of[module], graph[module], role,
                              component_of[module]))

    findings: list[Finding] = []
    for component in components:
        if len(component) > 1:
            findings.append(Finding(
                "cycle",
                f"cycle {' -> '.join(component)} (collapsed to one node at level "
                f"{level_of[component[0]]}): fix the import or the boundary"))

    models, model_findings = read_models(root)
    findings.extend(model_findings)
    features, feature_findings = place_features(models, level_of, index)
    findings.extend(feature_findings)

    declared = {module for feature in features for module in feature.elements}
    unmapped = sorted(set(graph) - declared)
    if unmapped:
        shown = ", ".join(unmapped[:5]) + (" …" if len(unmapped) > 5 else "")
        noun = "module is" if len(unmapped) == 1 else "modules are"
        findings.append(Finding(
            "unmapped-modules",
            f"{len(unmapped)} {noun} in no model: {shown} — not the core by default; add a "
            "model to bring one into the system"))
    findings.sort(key=lambda finding: (finding.kind, finding.message))

    system = sum(1 for module in modules if module.deps or module.id in incoming)
    return Map(tuple(modules), tuple(features), tuple(findings), source,
               len(modules), system, len(modules) - system,
               sum(1 for component in components if len(component) > 1))


# --- rendering ---------------------------------------------------------------------------------

def _code(value: str) -> str:
    return f"`{value}`"


def _component_label(members: list[str]) -> str:
    """A strongly connected component is ONE node: `a + b` is the collapsed cycle."""
    return " + ".join(members)


def _depends(deps: tuple[str, ...]) -> str:
    return ", ".join(_code(dep) for dep in deps) if deps else "—"


def _area_level(features: tuple[Feature, ...]) -> str:
    known = [feature.level for feature in features if feature.level is not None]
    return str(max(known)) if known else "unknown"


def render_map(mapping: Map) -> str:
    """The document. Sorted inputs, no clock, no absolute path: the same tree gives the
    same bytes."""
    lines: list[str] = [
        "# System map",
        "",
        "<!-- generated by guards/system_map.py — do not edit; run "
        "`python3 guards/system_map.py --write` -->",
        "",
        f"{mapping.facts_count} modules ({mapping.system_count} in the system, "
        f"{mapping.isolated_count} isolated) · {mapping.cycles} cycles · "
        f"{len(mapping.features)} features · facts: {mapping.facts_source}",
        "",
        "## Levels — core first",
        "",
        "| Level | Module | Depends on | Role |",
        "|---|---|---|---|",
    ]
    for module in mapping.modules:
        if module.role == "isolated":
            continue
        lines.append(f"| {module.level} | {_code(module.id)} | {_depends(module.deps)} | "
                     f"{module.role or '—'} |")
    isolated = [module for module in mapping.modules if module.role == "isolated"]
    if isolated:
        shown = ", ".join(_code(module.id) for module in isolated[:3])
        shown += " …" if len(isolated) > 3 else ""
        noun = "module" if len(isolated) == 1 else "modules"
        lines.append(f"| 0 | {len(isolated)} isolated {noun} — {shown} (folded) | — | isolated |")

    lines += ["", "## Feature levels", ""]
    if mapping.features:
        lines += ["| Feature | Area | Level | Elements |", "|---|---|---|---|"]
        for feature in mapping.features:
            level = "unknown" if feature.level is None else str(feature.level)
            elements = (", ".join(_code(module) for module in feature.elements)
                        if feature.elements else "—")
            lines.append(f"| {_code(feature.slug)} | {feature.area or '—'} | {level} | "
                         f"{elements} |")
    else:
        lines.append("No feature model in this repository.")

    lines += ["", "## Layered diagram", ""]
    members: dict[int, list[str]] = {}
    component_level: dict[int, int] = {}
    component_of_id: dict[str, int] = {}
    for module in mapping.modules:
        members.setdefault(module.component, []).append(module.id)
        component_level.setdefault(module.component, module.level)
        component_of_id[module.id] = module.component
    cross = {(module.component, component_of_id[dep])
             for module in mapping.modules for dep in module.deps
             if component_of_id[dep] != module.component}
    drawn = {module.component for module in mapping.modules if module.deps}
    drawn.update(number for pair in cross for number in pair)
    if drawn:
        by_level: dict[int, list[int]] = {}
        for number in sorted(drawn):
            by_level.setdefault(component_level[number], []).append(number)
        lines += ["```mermaid", "flowchart BT"]
        for level in sorted(by_level):
            label = f"level {level}"
            if level == 0:
                label += " — core" if any(
                    any(module.role == "core" for module in mapping.modules
                        if module.component == number) for number in by_level[0]) \
                    else " — isolated"
            lines.append(f'  subgraph L{level}["{label}"]')
            for number in by_level[level]:
                lines.append(f'    n{number}["{_component_label(members[number])}"]')
            lines.append("  end")
        for source, target in sorted(cross):
            lines.append(f"  n{source} --> n{target}")
        lines.append("```")
    else:
        lines.append("No dependency edge in this repository.")

    lines += ["", "## Areas", ""]
    if mapping.features:
        grouped: dict[str | None, list[Feature]] = {}
        for feature in mapping.features:
            grouped.setdefault(feature.area, []).append(feature)
        order = sorted((area for area in grouped if area is not None), key=str.casefold)
        if None in grouped:
            order.append(None)
        lines += ["| Area | Level | Features |", "|---|---|---|"]
        for area in order:
            features = grouped[area]
            names = ", ".join(_code(feature.slug) for feature in features)
            lines.append(f"| {area or '—'} | {_area_level(tuple(features))} | {names} |")
    else:
        lines.append("No feature model in this repository.")

    lines += ["", "## Findings", ""]
    if mapping.findings:
        lines += [f"- {_code(finding.kind)}: {finding.message}" for finding in mapping.findings]
    else:
        lines.append("No findings.")
    lines.append("")
    return "\n".join(lines)


# --- files -------------------------------------------------------------------------------------

def read_document(path: Path) -> str | None:
    """The current document, or None when it does not exist. Any other read error is raised."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def write_document(path: Path, text: str) -> None:
    """Write atomically: a sibling temp file, then os.replace (same directory, both platforms)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _difference(current: str, expected: str) -> str:
    before = current.splitlines()
    after = expected.splitlines()
    for number, (old, new) in enumerate(zip(before, after), 1):
        if old != new:
            return f"line {number} differs: {old!r} is not {new!r}"
    return f"{abs(len(before) - len(after))} line(s) differ"


# --- the two entry points ----------------------------------------------------------------------

def run_guard(root: Path, out: Path, write: bool, strict: bool,
              facts_path: Path | None = None, strict_cycles: bool = False) -> int:
    facts, source = load_facts(root, facts_path)
    if facts is None:
        print(f"system-map: no code facts ({source})")
        if strict:
            print("system-map: --strict refuses a map with no levels to draw")
            return 1
        return 0

    mapping = build_map(Path(root), facts, source)
    text = render_map(mapping)
    if write:
        write_document(out, text)
        print(f"system-map: wrote {out} ({mapping.facts_count} modules, "
              f"{mapping.cycles} cycles)")
    else:
        current = read_document(out)
        if current is None:
            print(f"system-map: MISSING {out}")
            print("  run: python3 guards/system_map.py --write")
            return 1
        if current != text:
            print(f"system-map: STALE {out}")
            print(f"  {_difference(current, text)}")
            print("  run: python3 guards/system_map.py --write")
            return 1
        print(f"system-map: ok ({mapping.facts_count} modules, {mapping.cycles} cycles)")

    if mapping.cycles and strict_cycles:
        for finding in mapping.findings:
            if finding.kind == "cycle":
                print(f"system-map: {finding.message}")
        return 3
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="repository root")
    parser.add_argument("--facts", help="model-facts/1 JSON file")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="compare (the default)")
    action.add_argument("--write", action="store_true", help="regenerate the document")
    parser.add_argument("--strict", action="store_true",
                        help="no code facts is a failure, not a printed state")
    parser.add_argument("--strict-cycles", action="store_true",
                        help="a cycle is exit 3 (plain --check is green on a current document)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    write = False if args.check else args.write
    try:
        return run_guard(root, root / OUT, write, args.strict,
                         Path(args.facts) if args.facts else None, args.strict_cycles)
    except FactsError as error:
        print(f"system-map: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"system-map: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
