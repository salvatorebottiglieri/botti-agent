"""The host-owned policy: load it, canonicalise it, decide one call.

Deny by default, fail closed: a missing or malformed policy raises
``PolicyError`` (the route answers 503, nothing executes), no root allows
nothing, and a path is judged only after ``Path.resolve()`` so neither `..`
nor a symlink can smuggle a target outside an allowed root (L1).

A read-only root is a denial, never a consent question: a grant cannot widen
a grant that was never given (L2).

The shell allowlist authorises a *simple* command only. A string carrying a
live shell metacharacter is a compound command (`cat a && rm b`; a backtick or
`$(…)` inside double quotes still expands), so the allowlist never allows it:
it becomes the `shell-other` consent question, or a denial when that category
is off (L3).

A program that runs other code escapes the token rule entirely: `python3 -c
'…'`, `node -e`, `sh -c`, `pytest` reading `conftest.py` all carry a payload the
first token does not show. `shell_exec` names those programs, and naming one
there is the owner saying "ask me every time" — it is a question even when the
same program is on the allowlist.
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

#: The tools whose first argument is a filesystem path.
PATH_TOOLS: frozenset[str] = frozenset({"file_read", "grep"})

#: Shell programs that destroy data; `delete` gates them even when allowlisted.
DELETE_PROGRAMS: frozenset[str] = frozenset({"rm", "rmdir", "shred", "truncate"})

#: The categories `require_consent` may name; anything else is a typo.
CONSENT_CATEGORIES: frozenset[str] = frozenset({"write", "delete", "shell-other"})

#: Unquoted characters that make a shell command compound; the allowlist sees
#: one simple command or nothing.
_SHELL_METACHARACTERS: frozenset[str] = frozenset(";&|$`<>(){}\n")

#: Inside double quotes the shell still expands these two, so they stay live
#: there; a backslash escapes the character that follows it.
_DOUBLE_QUOTE_SPECIALS: frozenset[str] = frozenset("$`")

_POLICY_KEYS: frozenset[str] = frozenset(
    {"version", "roots", "shell_allowlist", "shell_exec", "require_consent"}
)
_ROOT_KEYS: frozenset[str] = frozenset({"path", "read_only"})


class PolicyError(Exception):
    """The policy file cannot be trusted; the sidecar fails closed."""


@dataclass(frozen=True, slots=True)
class Root:
    """One allowed root; ``read_only`` refuses every write beneath it."""

    path: Path
    read_only: bool = False


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    """The parsed policy: roots, the allowlist, the exec list, the consent categories."""

    roots: tuple[Root, ...]
    shell_allowlist: frozenset[str]
    require_consent: frozenset[str]
    shell_exec: frozenset[str] = frozenset()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AccessPolicy:
        """Validate one policy document; every surprise is a ``PolicyError``."""
        if not isinstance(data, dict):
            raise PolicyError("the policy must be a mapping")

        unknown = set(data) - _POLICY_KEYS
        if unknown:
            raise PolicyError(
                f"unknown top-level key(s): {', '.join(sorted(unknown))}; "
                f"known: {', '.join(sorted(_POLICY_KEYS))}"
            )

        version = data.get("version")
        if isinstance(version, bool) or version != 1:
            raise PolicyError(f"unsupported policy version: {version!r} (expected 1)")

        return cls(
            roots=_parse_roots(data.get("roots", [])),
            shell_allowlist=_parse_shell_allowlist(data.get("shell_allowlist", [])),
            shell_exec=_parse_shell_exec(data.get("shell_exec", [])),
            require_consent=_parse_require_consent(data.get("require_consent", [])),
        )


def _parse_roots(raw: Any) -> tuple[Root, ...]:
    """Canonicalise every root once, so a decision never resolves it again."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PolicyError("`roots` must be a list")

    roots: list[Root] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise PolicyError(f"roots[{index}] must be a mapping with a `path` key")

        unknown = set(entry) - _ROOT_KEYS
        if unknown:
            raise PolicyError(
                f"roots[{index}] has unknown key(s): {', '.join(sorted(unknown))}"
            )

        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            raise PolicyError(f"roots[{index}].path must be a non-empty string")
        if not Path(raw_path).is_absolute():
            raise PolicyError(f"roots[{index}].path must be absolute: {raw_path}")
        if not Path(raw_path).exists():
            raise PolicyError(f"roots[{index}].path does not exist: {raw_path}")

        read_only = entry.get("read_only", False)
        if not isinstance(read_only, bool):
            raise PolicyError(f"roots[{index}].read_only must be a boolean")

        roots.append(Root(path=Path(raw_path).resolve(), read_only=read_only))

    return tuple(roots)


def _parse_shell_allowlist(raw: Any) -> frozenset[str]:
    """The programs an un-consented shell call may run."""
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(
        isinstance(program, str) and program for program in raw
    ):
        raise PolicyError("`shell_allowlist` must be a list of program names")
    return frozenset(raw)


def _parse_shell_exec(raw: Any) -> frozenset[str]:
    """The programs that run other code, so they always need a human."""
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(
        isinstance(program, str) and program for program in raw
    ):
        raise PolicyError("`shell_exec` must be a list of program names")
    return frozenset(raw)


def _parse_require_consent(raw: Any) -> frozenset[str]:
    """The categories that need a human's approval; a typo must fail loudly."""
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise PolicyError("`require_consent` must be a list of categories")

    unknown = set(raw) - CONSENT_CATEGORIES
    if unknown:
        raise PolicyError(
            f"unknown consent categor(ies): {', '.join(sorted(unknown))}; "
            f"known: {', '.join(sorted(CONSENT_CATEGORIES))}"
        )
    return frozenset(raw)


def load_policy(path: Path) -> AccessPolicy:
    """Read and validate the policy file, naming it in every failure."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PolicyError(f"{path}: cannot read the access policy: {exc}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PolicyError(f"{path}: not valid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise PolicyError(
            f"{path}: the policy must be a YAML mapping, got {type(data).__name__}"
        )

    try:
        return AccessPolicy.from_dict(data)
    except PolicyError as exc:
        raise PolicyError(f"{path}: {exc}") from exc


def decide(policy: AccessPolicy, tool: str, args: Mapping[str, Any]) -> PolicyDecision:
    """Answer one tool call; total, so no bad input turns into an exception."""
    if tool in PATH_TOOLS:
        return _decide_path(policy, tool, _mapping(args), write=False)
    if tool == "file_write":
        return _decide_path(policy, tool, _mapping(args), write=True)
    if tool == "shell":
        return _decide_shell(policy, _mapping(args))
    return _deny(f"unknown tool: {tool}")


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """One answer: allow, deny, or ask the human — never both allow and ask."""

    allowed: bool
    needs_consent: bool
    reason: str
    target: str
    category: str | None = None


def _deny(reason: str, target: str = "") -> PolicyDecision:
    """One refusal: no consent offered, the reason and target named."""
    return PolicyDecision(allowed=False, needs_consent=False, reason=reason, target=target)


def _mapping(args: Any) -> Mapping[str, Any]:
    """A non-mapping args becomes empty, so the missing argument is the denial."""
    return args if isinstance(args, Mapping) else {}


def _inside(path: Path, root: Root) -> bool:
    """A root contains itself and everything beneath it, after canonicalisation."""
    return path == root.path or path.is_relative_to(root.path)


def _decide_path(
    policy: AccessPolicy, tool: str, args: Mapping[str, Any], *, write: bool
) -> PolicyDecision:
    """Judge a file path argument against the roots (L1, L2)."""
    raw = args.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return _deny(f"{tool} needs an absolute `path` argument")
    if not Path(raw).is_absolute():
        return _deny(f"{tool} path must be absolute: {raw}", raw)

    try:
        target = Path(raw).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        return _deny(f"{tool} path cannot be resolved: {exc}", raw)

    matches = [root for root in policy.roots if _inside(target, root)]
    if not matches:
        return _deny(f"{tool} path {target} is outside every allowed root", str(target))

    if write:
        # L2 is absolute: no write reaches a read-only root, even when a broader
        # root also contains the target (the narrower grant must not widen it).
        read_only_root = next((root for root in matches if root.read_only), None)
        if read_only_root is not None:
            return _deny(
                f"{tool} refused: {target} is inside the read-only root "
                f"{read_only_root.path}",
                str(target),
            )
        root = matches[0]
        if "write" in policy.require_consent:
            return PolicyDecision(
                allowed=False,
                needs_consent=True,
                reason=f"writing {target} needs your approval",
                target=str(target),
                category="write",
            )
    else:
        root = matches[0]

    return PolicyDecision(
        allowed=True,
        needs_consent=False,
        reason=f"{target} is inside the allowed root {root.path}",
        target=str(target),
    )


def _is_simple_command(command: str) -> bool:
    """True when the shell sees one program plus its arguments, nothing more.

    A quote state machine, not a parser: unquoted, any metacharacter (or a
    newline) makes the command compound. Single quotes are literal; inside
    double quotes `$` and a backtick stay live — the shell still expands them
    there — while a backslash escapes the next character.
    """
    quote: str | None = None
    index = 0
    while index < len(command):
        char = command[index]
        if quote == "'":
            if char == "'":
                quote = None
        elif quote == '"':
            if char == "\\":
                index += 1
            elif char == '"':
                quote = None
            elif char in _DOUBLE_QUOTE_SPECIALS:
                return False
        elif char in {"'", '"'}:
            quote = char
        elif char in _SHELL_METACHARACTERS:
            return False
        index += 1
    return quote is None


def _decide_shell(policy: AccessPolicy, args: Mapping[str, Any]) -> PolicyDecision:
    """Judge a shell call by program, shape, cwd and the consent categories.

    The `shell_exec` list is the switch for programs that run other code: the
    owner naming one there asks to be consulted every time, so no consent
    category is introduced for it. The `shell-exec` category on the decision is
    for the audit trail only.
    """
    raw = args.get("command")
    if not isinstance(raw, str) or not raw.strip():
        return _deny("shell needs a non-empty `command` argument")

    command = raw.strip()
    try:
        tokens = shlex.split(command)
    except ValueError as exc:
        return _deny(f"shell command cannot be parsed: {exc}", command)
    if not tokens or not Path(tokens[0]).name:
        return _deny(f"shell command has no program: {command}", command)
    program = Path(tokens[0]).name

    cwd_denial = _deny_working_dir(policy, args.get("working_dir"), command)
    if cwd_denial is not None:
        return cwd_denial

    if program in DELETE_PROGRAMS and "delete" in policy.require_consent:
        return PolicyDecision(
            allowed=False,
            needs_consent=True,
            reason=f"running {program!r} needs your approval (delete)",
            target=command,
            category="delete",
        )
    if not _is_simple_command(command):
        # `cat notes.txt && rm -rf /tmp/x` starts with an allowlisted program and
        # is still two commands: the allowlist authorises one simple command, so
        # the whole string falls to the shell-other question (L3).
        reason = (
            f"{command!r} is not a simple command, so the shell allowlist "
            "does not authorise it"
        )
        if "shell-other" in policy.require_consent:
            return PolicyDecision(
                allowed=False,
                needs_consent=True,
                reason=reason,
                target=command,
                category="shell-other",
            )
        return _deny(reason, command)
    if program in policy.shell_exec:
        return PolicyDecision(
            allowed=False,
            needs_consent=True,
            reason=f"{program!r} can run other code, so it needs your approval",
            target=command,
            category="shell-exec",
        )
    if program in policy.shell_allowlist:
        return PolicyDecision(
            allowed=True,
            needs_consent=False,
            reason=f"{program!r} is on the shell allowlist",
            target=command,
        )
    if "shell-other" in policy.require_consent:
        return PolicyDecision(
            allowed=False,
            needs_consent=True,
            reason=f"{program!r} is not on the shell allowlist and needs your approval",
            target=command,
            category="shell-other",
        )
    return _deny(f"{program!r} is not on the shell allowlist", command)


def _deny_working_dir(
    policy: AccessPolicy, raw: Any, command: str
) -> PolicyDecision | None:
    """The shell's cwd is an access target; deny when it escapes every root."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        return _deny("shell `working_dir` must be a path string", command)
    if not Path(raw).is_absolute():
        return _deny(f"shell `working_dir` must be absolute: {raw}", command)
    try:
        cwd = Path(raw).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        return _deny(f"shell `working_dir` cannot be resolved: {exc}", command)
    if not any(_inside(cwd, root) for root in policy.roots):
        return _deny(f"shell working directory {cwd} is outside every allowed root", command)
    return None
