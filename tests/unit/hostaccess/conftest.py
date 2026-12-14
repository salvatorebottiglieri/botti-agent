"""Shared doubles for the host access tests: one fake tool, one policy template.

`FakeTool` is the `Tool` every test in this package stands in for: it records
the arguments it was called with and answers a fixed `ToolResult`. The policy
template keeps the YAML shape in one place, so a test names the roots and the
two lists instead of re-writing the document.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cortex.tools.interfaces import Tool, ToolResult


class FakeTool(Tool):
    """A `Tool` that records every call and answers with a fixed result."""

    def __init__(
        self,
        name: str,
        *,
        output: str = "fake-output",
        execution_time_ms: float | None = 2.0,
        success: bool = True,
        error: str | None = None,
        raises: Exception | None = None,
    ) -> None:
        self._name = name
        self._output = output
        self._execution_time_ms = execution_time_ms
        self._success = success
        self._error = error
        self._raises = raises
        self.calls: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return f"fake {self._name}"

    async def execute(self, arguments: dict[str, Any]) -> ToolResult:
        self.calls.append(dict(arguments))
        if self._raises is not None:
            raise self._raises
        return ToolResult(
            tool_call_id="",
            tool_name=self._name,
            success=self._success,
            output=self._output if self._success else None,
            error=self._error,
            execution_time_ms=self._execution_time_ms,
        )


def write_policy(
    path: Path,
    roots: Sequence[Path | tuple[Path, bool]],
    *,
    shell_allowlist: str = "[git, ls, cat]",
    shell_exec: str | None = None,
    require_consent: str = "[write, delete, shell-other]",
) -> Path:
    """Write a policy document; a `(path, True)` root is read-only."""
    lines = ["version: 1", "roots:"]
    for root in roots:
        root_path, read_only = (root, False) if isinstance(root, Path) else root
        lines.append(f"  - path: {root_path}")
        if read_only:
            lines.append("    read_only: true")
    lines.append(f"shell_allowlist: {shell_allowlist}")
    if shell_exec is not None:
        lines.append(f"shell_exec: {shell_exec}")
    lines.append(f"require_consent: {require_consent}")
    path.write_text("\n".join(lines) + "\n")
    return path
