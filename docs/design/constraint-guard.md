# Program design — constraint-guarded tool selection

> Not a source of truth: the behaviour is specified by issue #123, ADR-0024 and
> `docs/specs/agentic-loop.md`. This file owns only the shapes for the change
> and expires when the implementation lands.

Feature: `constraint-guard` · Tracker: #123 · Branch: `feat-123-constraint-guard`

## Why

`ContextBuilder.build()` advertises every registered tool schema to the
Reasoner. A tool whose environment is broken (no shell interpreter, an
inaccessible default working directory) is selected anyway, fails, and costs a
loop iteration plus the tokens spent on the failed call and its observation.
The change inserts a small deterministic filter between tool assembly and the
`Context` the Reasoner receives.

## Shape

- `ToolPrecondition` and `ConstraintContext` are shared tools vocabulary in
  `cortex.tools.interfaces`; the guard and its checker table are in
  `cortex.tools.constraints`.
- `Tool.preconditions` defaults to `[]`; `ShellTool` declares
  `filesystem.accessible` on its default working directory and
  `shell.available`; `AskUserTool` declares `session.present`.
- `ConstraintGuard.filter_tools(tools, context)` keeps a schema unless a checker
  proves one of its preconditions false. Unknown tools, unknown conditions and
  a raising checker/property keep the tool (fail open).
- `ContextBuilder` owns one guard, wired by `main.py` and the eval runner.
  `_satisfiable_tools(session_id)` is the single call site in both `build()` and
  `build_quick()`; it filters before the `Context` is constructed, so the guard
  re-runs on every iteration.
- The Reasoner is unchanged: it receives `context.tools`.

## Call stack

```diff
 ContextBuilder.build()
+  _satisfiable_tools(session_id)
+    _get_tools()
+    ConstraintGuard.filter_tools(tools, ConstraintContext(session_id))
+      Tool.preconditions
+      ConstraintGuard._failed_precondition(preconditions, context)
+        filesystem.accessible / shell.available / session.present checkers
   Context(... tools=filtered ...)
 Reasoner.reason(context)
```

## File tree

```diff
 docs
+  └── design/constraint-guard.md       # NEW — this program design
 src/cortex/tools
+  ├── constraints.py                  # NEW — guard, context, checker table
~  ├── interfaces.py                   # MODIFIED — Tool.preconditions, ToolPrecondition
~  ├── __init__.py                     # MODIFIED — publish the names through the door
~  └── meta
~     ├── shell.py                     # MODIFIED — working-directory + interpreter preconditions
~     └── ask_user.py                  # MODIFIED — session precondition
 src/cortex/agentic
~  └── context_builder.py              # MODIFIED — one guard call before Context construction
 src/cortex/main.py                    # MODIFIED — build and pass the guard
 src/cortex/eval/runner.py             # MODIFIED — same in the eval loop
 pyproject.toml                        # MODIFIED — protect cortex.tools.constraints
 tests/unit
+  └── test_tools_constraints.py       # NEW — checker and filter behaviour
~  ├── agentic/test_context_builder.py # MODIFIED — filter/reappear at the builder seam
~  ├── test_main_wiring.py             # MODIFIED — the loop builder owns the guard
~  └── test_module_doors.py            # MODIFIED — new names at the door
```

## Type signatures

```json design
{
  "feature": "constraint-guard",
  "signatures": [
    {
      "module": "src/cortex/agentic/context_builder.py",
      "language": "python",
      "code": "async def build(self, session_id: UUID, user_message: str, mode: Mode, *, goal_id: UUID | None = None, fact_types: list[str] | None = None) -> Context:\n    ..."
    },
    {
      "module": "src/cortex/agentic/context_builder.py",
      "language": "python",
      "code": "def _satisfiable_tools(self, session_id: UUID) -> list[Any]:\n    ..."
    },
    {
      "module": "src/cortex/tools/constraints.py",
      "language": "python",
      "code": "def filter_tools(self, tools: list[ToolDefinition], context: ConstraintContext) -> list[ToolDefinition]:\n    ..."
    },
    {
      "module": "src/cortex/tools/constraints.py",
      "language": "python",
      "code": "def _failed_precondition(self, preconditions: list[ToolPrecondition], context: ConstraintContext) -> ToolPrecondition | None:\n    ..."
    },
    {
      "module": "src/cortex/tools/interfaces.py",
      "language": "python",
      "code": "def preconditions(self) -> list[ToolPrecondition]:\n    ..."
    },
    {
      "module": "src/cortex/tools/meta/shell.py",
      "language": "python",
      "code": "def preconditions(self) -> list[ToolPrecondition]:\n    ..."
    },
    {
      "module": "src/cortex/tools/meta/ask_user.py",
      "language": "python",
      "code": "def preconditions(self) -> list[ToolPrecondition]:\n    ..."
    },
    {
      "module": "src/cortex/main.py",
      "language": "python",
      "code": "async def initialize_app() -> CortexApp:\n    ..."
    },
    {
      "module": "src/cortex/eval/runner.py",
      "language": "python",
      "code": "def _build_loop(llm_client: LLMClient, sandbox: TaskSandbox, *, max_iterations: int, rules: Sequence[Rule]) -> AgentLoop:\n    ..."
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "ContextBuilder.build", "kind": "mod", "module": "src/cortex/agentic/context_builder.py"},
      {"id": "ContextBuilder._satisfiable_tools", "kind": "mod", "module": "src/cortex/agentic/context_builder.py"},
      {"id": "ConstraintGuard.filter_tools", "kind": "mod", "module": "src/cortex/tools/constraints.py"},
      {"id": "ConstraintGuard._failed_precondition", "kind": "mod", "module": "src/cortex/tools/constraints.py"}
    ],
    "edges": [
      {"from": "ContextBuilder.build", "to": "ContextBuilder._satisfiable_tools"},
      {"from": "ContextBuilder._satisfiable_tools", "to": "ConstraintGuard.filter_tools"},
      {"from": "ConstraintGuard.filter_tools", "to": "ConstraintGuard._failed_precondition"}
    ]
  },
  "contracts": [
    {
      "site": "ContextBuilder.build",
      "callee": "ContextBuilder._satisfiable_tools",
      "exits": [
        {"kind": "returns", "type": "list[Any] — the schemas whose preconditions hold now", "handled_at": "src/cortex/agentic/context_builder.py: `tools = self._satisfiable_tools(session_id)` in build() and build_quick(); the list goes into Context(tools=...)"},
        {"kind": "absent", "type": "[] — an unavailable registry or every tool filtered out", "handled_at": "src/cortex/agentic/context_builder.py: _get_tools() catches registry errors and returns []; Context is built with no tools, Reasoner passes tools=None, chat still works"},
        {"kind": "raises", "type": "no ordinary exception — registry, precondition and checker failures are absorbed", "handled_at": "src/cortex/agentic/context_builder.py: _get_tools() try/except; src/cortex/tools/constraints.py: filter_tools() try/except around lookup, preconditions and each checker"},
        {"kind": "effect", "type": "none — reads the registry and environment, writes no state"}
      ]
    },
    {
      "site": "ContextBuilder._satisfiable_tools",
      "callee": "ConstraintGuard.filter_tools",
      "exits": [
        {"kind": "returns", "type": "list[ToolDefinition] in input order", "handled_at": "src/cortex/agentic/context_builder.py: the return value is assigned to `tools` in both entry points"},
        {"kind": "absent", "type": "[] when there are no registrations or all are filtered", "handled_at": "src/cortex/agentic/context_builder.py: Context.tools is empty; the loop runs tool-less"},
        {"kind": "raises", "type": "no ordinary exception — the guard catches lookup/checker/precondition failures", "handled_at": "src/cortex/tools/constraints.py: filter_tools() try/except blocks; an unknown condition is logged and the tool kept"},
        {"kind": "effect", "type": "`logger.info` per filtered tool; no state change"}
      ]
    },
    {
      "site": "ConstraintGuard.filter_tools",
      "callee": "ConstraintGuard._failed_precondition",
      "exits": [
        {"kind": "returns", "type": "ToolPrecondition | None — the first false precondition", "handled_at": "src/cortex/tools/constraints.py: filter_tools() assigns `failed`; non-None drops the schema and logs its description"},
        {"kind": "absent", "type": "None — every precondition holds or no checker knows the condition", "handled_at": "src/cortex/tools/constraints.py: filter_tools() appends the definition unchanged"},
        {"kind": "raises", "type": "no ordinary exception — a raising checker is logged and treated as holding", "handled_at": "src/cortex/tools/constraints.py: _failed_precondition() try/except around the checker call"},
        {"kind": "effect", "type": "logging only; no state change"}
      ]
    }
  ]
}
```

## Tests (the exits above are the list)

- A false precondition removes the tool; a true one keeps it.
- `filesystem.accessible` keeps a directory and removes a file or missing path.
- Unknown condition, missing registry entry, raising checker, raising
  `preconditions` property and raising registry lookup all keep the tool.
- No precondition is never filtered; several preconditions: any false one wins.
- Filter order is deterministic and preserves the input order.
- The real meta tools are not over-filtered, and their declared conditions are
  pinned (`shell`: `filesystem.accessible` + `shell.available`; `ask_user`:
  `session.present`).
- At the `ContextBuilder` seam, a false condition removes the tool from
  `Context.tools` and the tool reappears on the next `build()` once it holds.
- The composition root's loop builder owns a `ConstraintGuard`.

## Decision — filter in ContextBuilder, before the Context is constructed

- **Choice**: `ContextBuilder` owns the guard and calls it through one
  `_satisfiable_tools(session_id)` helper in both `build()` and `build_quick()`,
  before constructing `Context`. The Reasoner is unchanged.
- **Alternatives rejected**: filtering inside `Reasoner.reason()`/`reason_stream()`
  would put selection policy in the generation component and need two call
  sites; filtering after constructing `Context` would mutate the object and let
  a checker inspect the unfiltered tool list.
- **Consequences**: the LLM receives fewer tools when the environment is broken;
  the filter runs once per iteration, so recovery needs no loop state; the
  reasoner and its streaming contract are untouched.
- **Owner sign-off**: 2026-12-09 — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

## Decision — environment-bound preconditions, fail open on gaps

- **Choice**: preconditions may inspect only the environment and the small
  `ConstraintContext`; a missing checker, a raising checker/property or a tool
  missing from the registry keeps the tool. Per-call argument facts (a
  `file_read` path that does not exist) are not preconditions.
- **Alternatives rejected**: modelling call arguments would require the model
  to have chosen the call before filtering, which is backwards; treating a
  missing checker as a rejection would let a typo silently hide a working tool;
  fallback hints in the prompt would add tokens on every iteration.
- **Consequences**: the guard prevents environment failures, not bad arguments;
  those remain tool-result observations. The guard is not a security boundary.
- **Owner sign-off**: 2026-12-09 — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".
