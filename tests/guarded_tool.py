"""A tool whose only job is to carry declarative preconditions in tests."""

from __future__ import annotations

from typing import Any

from cortex.tools import ToolPrecondition
from cortex.tools.interfaces import Tool, ToolResult


class GuardedTool(Tool):
    """A tool with declarative preconditions and no behaviour of its own."""

    def __init__(
        self,
        name: str,
        preconditions: list[ToolPrecondition] | None = None,
    ) -> None:
        self._name = name
        self._preconditions = preconditions or []

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return f"{self._name} tool"

    @property
    def preconditions(self) -> list[ToolPrecondition]:
        return self._preconditions

    async def execute(self, arguments: dict[str, Any]) -> ToolResult:
        return ToolResult(tool_call_id="", tool_name=self.name, success=True)
