# ADR-0024: Constraint-guarded tool selection

## Status

Accepted (2026-12-09). Implemented by #123.

## Context

`ContextBuilder.build()` hands every registered tool schema to the `Reasoner`,
which advertises all of them to the LLM. A tool whose environment is broken is
therefore selected anyway, fails, and costs an extra loop iteration plus the
tokens spent on the failed call and its observation. The research note
[neurosymbolic-ideas.md](../research/neurosymbolic-ideas.md) §3 proposed a small
symbolic layer between tool assembly and the Reasoner that removes tools whose
preconditions are false. Issue #123 adopted the shape and asked for an ADR
before implementation.

The insertion point matters: the filter must run *inside* `ContextBuilder.build()`,
which the loop calls once per iteration, so a tool filtered this iteration is
evaluated again next iteration. That is what makes a temporarily unavailable
tool reappear, without any loop state to reset.

## Decision

1. **The guard is a tools-module implementation, wired by the composition
   root.** `ConstraintGuard` lives in `src/cortex/tools/constraints.py` and is
   published through the `cortex.tools` door next to the registry it queries.
   `main.py` (and the eval runner, which builds a real loop) constructs it and
   passes it to `ContextBuilder`; the builder has no default, so no composition
   silently runs without the guard.
2. **Preconditions are declarative on the tool.** `Tool.preconditions` returns
   `list[ToolPrecondition]` and defaults to empty. `ToolPrecondition` and
   `ConstraintContext` are shared vocabulary and live in `tools/interfaces.py`;
   a precondition is a condition name, literal parameters, and a human-readable
   reason. The guard resolves the name against
   a small checker table; it performs no I/O beyond the cheap
   filesystem/environment probes the checker itself owns.
3. **The filter is conservative: it removes a tool only when a checker proves a
   precondition false.** No preconditions, an unknown tool name, or an unknown
   condition name all keep the tool. A missing checker is a gap in the guard's
   knowledge, not evidence against the tool, so failing open is the safe choice
   for a filter whose job is to reduce errors, not to enforce security. A
   checker or precondition property that raises is a guard bug: it is logged
   and the tool is kept, so the filter adds no failure mode to context assembly.
4. **Only environment-bound preconditions are modelled.** A precondition is
   evaluated before the model chooses the tool call, so it cannot depend on the
   call's arguments. `shell` therefore declares `filesystem.accessible` on its
   default working directory (`.`), `shell.available` (the OS interpreter
   `asyncio.create_subprocess_shell` will spawn exists), and `ask_user` declares
   `session.present` (the context has a session to deliver the question to).
   Per-call argument facts — "the file passed to `file_read` exists" — are
   deliberately *not* preconditions: the path is chosen after the filter runs.
   They remain tool-result errors.
5. **Every iteration re-filters.** `ContextBuilder.build()` and `build_quick()`
   call the guard on freshly assembled schemas, so no state is cached and a
   precondition that becomes true again is visible on the next turn.
6. **No Reasoner change.** The LLM receives `context.tools`; filtering the list
   before the `Context` is constructed is enough. Filtered tool names are logged
   at info level for operators, not injected into the prompt.

## Alternatives rejected

- **Filter inside `Reasoner.reason()`.** It looks closer to the LLM call, but it
  would put selection policy in the component whose job is generation, and it
  would have to filter twice (streaming and non-streaming). The `Context` is the
  one seam both paths share.
- **A `filtered_tools` field on `Context` plus a prompt note explaining why each
  tool is missing.** The research sketch suggested fallback hints, but the issue
  only requires absence, and the note adds prompt tokens for every filtered tool
  on every iteration. The tool result already explains a failed call; start with
  the cheap version.
- **Placeholder resolution (`${working_dir}`, `${path}`) against `Context`.** The
  context carries no working directory or pending call arguments, so the
  placeholders could only resolve to nothing. A resolution mechanism with no
  source is speculative; preconditions take literal parameters today.
- **Treating a missing checker as a rejection.** A typo in a condition name
  would silently hide a working tool from the model. The guard logs the unknown
  name at debug level and keeps the tool.

## Consequences

- Adding a precondition is a property on the tool plus, if the condition is
  new, one checker entry. The reasoner, loop and registry are untouched.
- The guard currently keeps tools that fail for a bad *argument* (missing file,
  unwritable path). Those remain observations fed back to the model. A future
  tool whose availability is knowable from the environment can declare it
  without a new seam.
- The filter is deterministic and synchronous, so it cannot add latency or a
  failure mode to context assembly. `ContextBuilder` still degrades to an empty
  tool list if the registry itself raises.
- `cortex.tools.constraints` is an implementation submodule, so the tools
  `protected` contract and the module map list it (ADR-0023).
