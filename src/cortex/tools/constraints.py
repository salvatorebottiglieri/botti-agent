"""Declarative tool preconditions and the guard that filters tool schemas (#123).

A tool declares preconditions it needs; :class:`ConstraintGuard` removes its
schema from the list the reasoner advertises only when a checker *proves* one
precondition false. The filter is synchronous, deterministic and runs on every
`ContextBuilder.build()` and `build_quick()`, so a temporarily unavailable tool
reappears on the next iteration. See ADR-0024.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable

from cortex.tools.interfaces import (
    ConstraintContext,
    ToolDefinition,
    ToolPrecondition,
    ToolRegistry,
)

logger = logging.getLogger(__name__)

#: The interpreter ``asyncio.create_subprocess_shell`` uses when no executable
#: is given on POSIX (Windows uses ``COMSPEC`` instead).
_POSIX_SHELL = "/bin/sh"


Checker = Callable[[ToolPrecondition, ConstraintContext], bool]


class ConstraintGuard:
    """Filters tool schemas whose preconditions are demonstrably false."""

    def __init__(self, tool_registry: ToolRegistry) -> None:
        self._registry = tool_registry
        self._checkers: dict[str, Checker] = {
            "filesystem.accessible": self._filesystem_accessible,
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
        knows, is kept: the guard removes only what it can prove unusable. A
        checker or precondition property that raises is a bug in the guard, so
        it is logged and the tool is kept rather than breaking context assembly.
        """
        passed: list[ToolDefinition] = []
        for definition in tools:
            try:
                tool = self._registry.get(definition.name)
            except Exception:
                self._keep(definition, "Could not look up tool")
                passed.append(definition)
                continue
            if tool is None:
                passed.append(definition)
                continue

            try:
                preconditions = tool.preconditions
            except Exception:
                self._keep(definition, "Could not read preconditions of")
                passed.append(definition)
                continue

            try:
                failed = self._failed_precondition(preconditions, context)
            except Exception:
                self._keep(definition, "Could not evaluate a precondition of")
                failed = None
            if failed is None:
                passed.append(definition)
            else:
                logger.info(
                    "Constraint guard filtered tool %r: %s",
                    definition.name,
                    failed.description or failed.condition,
                )
        return passed

    def _keep(self, definition: ToolDefinition, reason: str) -> None:
        logger.warning("%s %r; keeping it", reason, definition.name, exc_info=True)

    def _failed_precondition(
        self,
        preconditions: list[ToolPrecondition],
        context: ConstraintContext,
    ) -> ToolPrecondition | None:
        """The first precondition proved false, or ``None`` when all hold."""
        for precondition in preconditions:
            checker: Checker | None = self._checkers.get(precondition.condition)
            if checker is None:
                logger.debug(
                    "No checker for constraint %r; keeping the tool",
                    precondition.condition,
                )
                continue
            try:
                holds = checker(precondition, context)
            except Exception:
                logger.warning(
                    "Constraint checker %r failed; keeping the tool",
                    precondition.condition,
                    exc_info=True,
                )
                continue
            if not holds:
                return precondition
        return None

    def _filesystem_accessible(
        self,
        precondition: ToolPrecondition,
        _context: ConstraintContext,
    ) -> bool:
        path = precondition.params.get("path")
        if path is None:
            logger.debug("Constraint %r has no path; keeping the tool", precondition.condition)
            return True
        return os.path.isdir(path) and os.access(path, os.X_OK)

    def _shell_available(
        self,
        _precondition: ToolPrecondition,
        _context: ConstraintContext,
    ) -> bool:
        """The OS interpreter ``asyncio.create_subprocess_shell`` will spawn."""
        if os.name == "nt":
            comspec = os.environ.get("COMSPEC")
            return (
                comspec is not None
                and os.path.isfile(comspec)
                and os.access(comspec, os.X_OK)
            )
        return os.path.isfile(_POSIX_SHELL) and os.access(_POSIX_SHELL, os.X_OK)

    def _session_present(
        self,
        _precondition: ToolPrecondition,
        context: ConstraintContext,
    ) -> bool:
        return context.session_id is not None
