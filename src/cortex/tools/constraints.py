"""Declarative tool preconditions and the guard that filters tool schemas (#123).

A tool declares preconditions it needs; :class:`ConstraintGuard` removes its
schema from the list the reasoner advertises only when a checker *proves* one
precondition false. The filter is synchronous, deterministic and runs on every
`ContextBuilder.build()`, so a temporarily unavailable tool reappears on the
next iteration. See ADR-0024.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from cortex.tools.interfaces import ToolDefinition, ToolRegistry

logger = logging.getLogger(__name__)

#: The interpreter ``asyncio.create_subprocess_shell`` uses when no executable
#: is given on POSIX (Windows uses ``COMSPEC`` instead).
_POSIX_SHELL = "/bin/sh"


@dataclass(frozen=True, slots=True)
class ToolPrecondition:
    """A condition that must hold before a tool is offered to the model."""

    condition: str
    params: dict[str, str] = field(default_factory=dict)
    description: str = ""


class ConstraintContext(Protocol):
    """The part of the reasoning context a precondition may inspect."""

    @property
    def session_id(self) -> UUID | None:
        """The session the turn belongs to, if any."""
        ...


Checker = Callable[[ToolPrecondition, ConstraintContext], bool]


class ConstraintGuard:
    """Filters tool schemas whose preconditions are demonstrably false."""

    def __init__(self, tool_registry: ToolRegistry) -> None:
        self._registry = tool_registry
        self._checkers: dict[str, Checker] = {
            "shell.available": self._shell_available,
            "session.present": self._session_present,
        }

    def filter_tools(
        self,
        tools: list[ToolDefinition],
        context: ConstraintContext,
    ) -> list[ToolDefinition]:
        """Return the schemas whose preconditions hold, in the input order.

        A tool missing from the registry, or declaring a condition no checker
        knows, is kept: the guard removes only what it can prove unusable.
        """
        passed: list[ToolDefinition] = []
        for definition in tools:
            tool = self._registry.get(definition.name)
            if tool is None or self._satisfied(tool.preconditions, context):
                passed.append(definition)
            else:
                logger.info("Constraint guard filtered tool %r", definition.name)
        return passed

    def _satisfied(
        self,
        preconditions: list[ToolPrecondition],
        context: ConstraintContext,
    ) -> bool:
        for precondition in preconditions:
            checker: Checker | None = self._checkers.get(precondition.condition)
            if checker is None:
                logger.debug(
                    "No checker for constraint %r; keeping the tool",
                    precondition.condition,
                )
                continue
            if not checker(precondition, context):
                return False
        return True

    def _shell_available(
        self,
        _precondition: ToolPrecondition,
        _context: ConstraintContext,
    ) -> bool:
        """The OS interpreter ``asyncio.create_subprocess_shell`` will spawn."""
        if os.name == "nt":
            return bool(os.environ.get("COMSPEC"))
        return os.path.isfile(_POSIX_SHELL) and os.access(_POSIX_SHELL, os.X_OK)

    def _session_present(
        self,
        _precondition: ToolPrecondition,
        context: ConstraintContext,
    ) -> bool:
        return context.session_id is not None
