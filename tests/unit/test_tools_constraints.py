"""The constraint guard removes only tools a checker proves unusable (#123).

Seam: `ConstraintGuard.filter_tools()` over the tool schemas the registry
publishes. Tests use the public `cortex.tools` door plus the protected module
to substitute the shell path and one checker; the tool fake is shared from
`tests.guarded_tool`.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

import cortex.tools.constraints as constraints
from cortex.tools import (
    AskUserTool,
    ConstraintContext,
    ConstraintGuard,
    InMemoryToolRegistry,
    ShellTool,
    ToolPrecondition,
    register_meta_tools,
)
from cortex.tools.interfaces import Tool, ToolDefinition
from tests.guarded_tool import GuardedTool


def _registry(*tools: Tool) -> InMemoryToolRegistry:
    registry = InMemoryToolRegistry()
    for tool in tools:
        registry.register(tool)
    return registry


def _context(session_id: object = ...) -> ConstraintContext:
    return ConstraintContext(
        session_id=uuid4() if session_id is ... else session_id
    )


def _names(definitions: list[ToolDefinition]) -> list[str]:
    return [definition.name for definition in definitions]


@pytest.fixture
def shell_missing(monkeypatch, tmp_path):
    """Point the checker at a path that is not an executable shell."""
    monkeypatch.setattr(constraints, "_POSIX_SHELL", str(tmp_path / "missing-sh"))


@pytest.fixture
def shell_present(monkeypatch, tmp_path):
    """Point the checker at an executable file standing in for the shell."""
    shell = tmp_path / "sh"
    shell.write_text("#!/bin/sh\n", encoding="utf-8")
    shell.chmod(0o755)
    monkeypatch.setattr(constraints, "_POSIX_SHELL", str(shell))


def test_a_false_precondition_removes_the_tool(shell_missing):
    registry = _registry(
        GuardedTool(
            "shell",
            [ToolPrecondition("shell.available", description="Needs a shell")],
        )
    )
    guard = ConstraintGuard(registry)

    assert guard.filter_tools(registry.get_schemas(), _context()) == []


def test_a_true_precondition_keeps_the_tool(shell_present):
    registry = _registry(
        GuardedTool(
            "shell",
            [ToolPrecondition("shell.available", description="Needs a shell")],
        )
    )
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["shell"]


def test_a_tool_without_preconditions_is_never_filtered():
    registry = _registry(GuardedTool("grep"))
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["grep"]


def test_an_unknown_condition_keeps_the_tool():
    """A missing checker is a gap, not a rejection: fail open."""
    registry = _registry(
        GuardedTool(
            "future_tool",
            [ToolPrecondition("future.condition", description="Not implemented yet")],
        )
    )
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == [
        "future_tool"
    ]


def test_a_schema_missing_from_the_registry_is_kept():
    """The filter cannot inspect a tool it does not own, so it keeps it."""
    definition = ToolDefinition(
        name="external",
        description="Registered elsewhere",
        input_schema={"type": "object"},
    )
    guard = ConstraintGuard(InMemoryToolRegistry())

    assert guard.filter_tools([definition], _context()) == [definition]


def test_session_present_keeps_the_tool_and_a_missing_session_removes_it():
    registry = _registry(
        GuardedTool(
            "ask_user",
            [ToolPrecondition("session.present", description="Needs a session")],
        )
    )
    guard = ConstraintGuard(registry)
    definitions = registry.get_schemas()

    assert _names(guard.filter_tools(definitions, _context())) == ["ask_user"]
    assert guard.filter_tools(definitions, _context(session_id=None)) == []


def test_any_false_precondition_removes_a_tool_with_several(shell_missing):
    registry = _registry(
        GuardedTool(
            "shell",
            [
                ToolPrecondition("session.present", description="Needs a session"),
                ToolPrecondition("shell.available", description="Needs a shell"),
            ],
        )
    )
    guard = ConstraintGuard(registry)

    assert guard.filter_tools(registry.get_schemas(), _context()) == []


def test_the_filter_is_deterministic_and_preserves_order(shell_missing):
    registry = _registry(
        GuardedTool("alpha"),
        GuardedTool(
            "beta",
            [ToolPrecondition("shell.available", description="Needs a shell")],
        ),
        GuardedTool("gamma"),
    )
    guard = ConstraintGuard(registry)
    definitions = registry.get_schemas()

    first = _names(guard.filter_tools(definitions, _context()))
    second = _names(guard.filter_tools(definitions, _context()))

    assert first == second == ["alpha", "gamma"]


def test_the_real_meta_tools_are_not_over_filtered(shell_present):
    registry = InMemoryToolRegistry()
    register_meta_tools(registry)
    guard = ConstraintGuard(registry)

    passed = guard.filter_tools(registry.get_schemas(), _context())

    assert _names(passed) == _names(registry.get_schemas())


def test_filesystem_accessible_keeps_an_existing_directory(tmp_path):
    registry = _registry(
        GuardedTool(
            "reader",
            [
                ToolPrecondition(
                    "filesystem.accessible",
                    params={"path": str(tmp_path)},
                    description="Directory must be accessible",
                )
            ],
        )
    )
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["reader"]


def test_filesystem_accessible_removes_a_file_or_a_missing_path(tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("content", encoding="utf-8")
    registry = _registry(
        GuardedTool(
            "file",
            [
                ToolPrecondition(
                    "filesystem.accessible",
                    params={"path": str(target)},
                    description="Directory must be accessible",
                )
            ],
        ),
        GuardedTool(
            "missing",
            [
                ToolPrecondition(
                    "filesystem.accessible",
                    params={"path": str(tmp_path / "gone")},
                    description="Directory must be accessible",
                )
            ],
        ),
    )
    guard = ConstraintGuard(registry)

    assert guard.filter_tools(registry.get_schemas(), _context()) == []


def test_a_raising_checker_keeps_the_tool():
    registry = _registry(
        GuardedTool(
            "fragile",
            [ToolPrecondition("test.explodes", description="Raises")],
        )
    )
    guard = ConstraintGuard(registry)

    def explode(_precondition, _context):
        raise RuntimeError("checker bug")

    guard._checkers["test.explodes"] = explode

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["fragile"]


def test_a_raising_precondition_property_keeps_the_tool():
    class _BrokenTool(GuardedTool):
        @property
        def preconditions(self):
            raise RuntimeError("property bug")

    registry = _registry(_BrokenTool("broken"))
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["broken"]


def test_real_tools_declare_their_environment_preconditions():
    assert {pre.condition for pre in ShellTool().preconditions} == {
        "filesystem.accessible",
        "shell.available",
    }
    assert [pre.condition for pre in AskUserTool().preconditions] == ["session.present"]


def test_a_raising_registry_keeps_the_tool(monkeypatch):
    registry = _registry(GuardedTool("unreachable"))
    guard = ConstraintGuard(registry)

    def fail(_name):
        raise RuntimeError("registry bug")

    monkeypatch.setattr(registry, "get", fail)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == [
        "unreachable"
    ]


def test_filesystem_accessible_without_a_path_keeps_the_tool():
    registry = _registry(
        GuardedTool(
            "reader",
            [
                ToolPrecondition(
                    "filesystem.accessible",
                    description="A missing parameter is not evidence",
                )
            ],
        )
    )
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["reader"]


def test_malformed_preconditions_keep_the_tool():
    registry = _registry(GuardedTool("broken", [object()]))
    guard = ConstraintGuard(registry)

    assert _names(guard.filter_tools(registry.get_schemas(), _context())) == ["broken"]
