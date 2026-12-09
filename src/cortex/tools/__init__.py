"""Tools module - Tool Registry, Executor, and Meta Tools."""

from cortex.shared.access import CONSENT_CONTROL
from cortex.tools.access_client import (
    PendingConsent,
    SidecarToolExecutor,
    read_token,
)
from cortex.tools.constraints import ConstraintGuard
from cortex.tools.executor import (
    DefaultToolExecutor,
    ExecutionMetrics,
    ToolExecutionError,
    ToolNotFound,
    ToolTimeout,
    ToolValidationError,
)
from cortex.tools.interfaces import (
    ConstraintContext,
    Tool,
    ToolCall,
    ToolDefinition,
    ToolErrorSeverity,
    ToolExecutor,
    ToolPrecondition,
    ToolRegistry,
    ToolResult,
)
from cortex.tools.meta import (
    AskUserTool,
    FileReadTool,
    FileWriteTool,
    GrepTool,
    ShellTool,
    get_meta_tools,
    register_meta_tools,
)
from cortex.tools.meta.ask_user import ASK_USER_CONTROL, ASK_USER_TOOL_NAME
from cortex.tools.registry import (
    InMemoryToolRegistry,
    ToolAlreadyRegisteredError,
    ToolNotFoundError,
    ToolRegistrar,
)

__all__ = [
    # Interfaces
    "Tool",
    "ToolCall",
    "ToolDefinition",
    "ToolErrorSeverity",
    "ToolExecutor",
    "ToolRegistry",
    "ToolResult",

    # Constraints
    "ConstraintContext",
    "ConstraintGuard",
    "ToolPrecondition",

    # Registry
    "InMemoryToolRegistry",
    "ToolAlreadyRegisteredError",
    "ToolNotFoundError",
    "ToolRegistrar",

    # Executor
    "DefaultToolExecutor",
    "ExecutionMetrics",
    "SidecarToolExecutor",
    "PendingConsent",
    "read_token",
    "ToolExecutionError",
    "ToolNotFound",
    "ToolTimeout",
    "ToolValidationError",

    # Meta tools
    "ASK_USER_CONTROL",
    "ASK_USER_TOOL_NAME",
    "AskUserTool",
    "CONSENT_CONTROL",
    "FileReadTool",
    "FileWriteTool",
    "GrepTool",
    "ShellTool",
    "get_meta_tools",
    "register_meta_tools",
]
