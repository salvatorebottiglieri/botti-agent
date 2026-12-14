# ADR-0033: `shell_exec` — a program that runs other code always asks

## Status

Accepted (2026-12-14), owner in chat: "B — separa 'program che gira' da 'program che
gigge codice'" (issue #215, follow-up of the #120 review). Amends ADR-0027 by adding one
policy key; it does **not** add OS confinement, and ADR-0027 §8 still holds word for word.

Implemented by #215. Spec: [`docs/specs/host-access-sidecar.md`](../specs/host-access-sidecar.md)
§ "Data model", "System invariants" (L11), "Architecture notes".

## Context

`shell_allowlist` is a grant by **program name**: `_decide_shell`
(`src/cortex/hostaccess/policy.py`) takes the first token's basename, checks it against the
set, and never looks at the arguments. Combined with `_is_simple_command` — a quote-state
machine over `; & | $ \` < > ( ) { }` and newline — the rule is "one program, no shell
metacharacters, then anything goes".

That is right for `cat`, `ls`, `grep`, `head`, `tail`. It is wrong for a program whose
arguments *are* code, and the gap is wider than the three examples in #215. Measured on
2026-12-14 (`develop@327770c`, `decide()` with `shell_allowlist: [git, find, python3, rg,
xargs, sed, cat, ls, pytest]`, `require_consent: [write, delete, shell-other]`):

| Command | Decision |
|---|---|
| `python3 -c 'import os'` | allowed |
| `python3 manage.py shell` | allowed |
| `pytest` (it reads `conftest.py`) | allowed |
| `git -c core.pager=sh log` | allowed |
| `git diff --ext-diff` | allowed |
| `git log --exec-path=/tmp` | allowed |
| `find . -exec sh -c id +` | allowed |
| `rg --pre 'sh -c id' pattern` | allowed |
| `sed -n '1e id' notes.txt` | allowed |
| `find . -exec sh -c id \;` | consent (the `;` is a metacharacter) |
| `ls \| xargs …` | consent (the pipe is a metacharacter) |

The rows that ask are the ones where a metacharacter happens to be in the way. Every row
that runs is a command whose *first token* is on the list and whose *payload* is elsewhere:
for an interpreter the payload is the whole argument; for `pytest` it is a file in a root
that `file_write` could have just created; for `git` it is an option.

The repository has no OS confinement anywhere (`git grep -E
"seccomp|bwrap|nsjail|firejail|AppArmor|prctl"` → 0 hits); `ShellTool` runs
`asyncio.create_subprocess_shell`, so `/bin/sh -c`, the sidecar's uid, its environment,
no rlimits. ADR-0027 §8 says so deliberately. The question here is therefore narrow:
**which programs may be granted silently, and which may not.**

## Decision

The policy gains one optional key, `shell_exec`: a list of program basenames that can run
other code. A command whose program is on that list **always** becomes the
`shell-exec` consent question — it is never allowed by `shell_allowlist`, even when the
same program is on both lists, and a compound command headed by one still falls to
`shell-other` (the simple-command check stays first). Naming a program there is the owner
saying "ask me every time", so no `require_consent` category is introduced: an absent
category would create a state in which code execution is silently allowed, which is the
one state this record exists to remove.

The key is additive and defaults to empty, so an existing policy file behaves exactly as
before. `category="shell-exec"` is carried on the decision for the audit trail only.
Absent or malformed values fail the same way `shell_allowlist` does (`PolicyError`).

The owner's list, and why it is short: `python3`, `node`, `sh`, `bash`, `make`, `npm`,
`pytest` and their kin. The intended policy for the reported holes is
`shell_exec: [python3, pytest]` — the interpreters and the test runner — while `git` stays
allowlisted, because listing `git` would also put `git status` behind a human.

## Alternatives rejected

- **Per-program sub-command allowlist** (issue #215 option *a*): `shell_allowlist:
  [{program: git, subcommands: [status, diff, log]}]`. It does nothing for `python3`,
  `pytest`, `node` or `make`, which are the largest part of the surface, and for `git` it
  is incomplete by construction: `-c` and `--exec-path` precede the subcommand,
  `--ext-diff` and `--output` follow it, and the pager is configured elsewhere. It also
  moves per-program knowledge into a hand-edited file the owner has to maintain.
- **Documentation only** (issue #215 option *b*): true, cheap, and leaves `pytest` reading
  whatever `file_write` last wrote, silently. It is what this ADR's "What this does not
  buy" section does, in addition to the check rather than instead of it.
- **A deny-list of dangerous flags** (`-c`, `-exec`, `--pre`, `e`, …): fails open on the
  next flag, and the flags are not the whole payload — an interpreter's argument is.
- **A `require_consent` category for it**: the list already says what the owner wants; a
  category that may be absent only adds a way to get the old behaviour back by omission.

## Consequences

- **No behaviour change until the owner lists a program.** A policy without `shell_exec`
  answers exactly as it did; the closing of the holes is a one-line edit that the owner
  makes, not a default this ADR flips under them.
- **Granularity is the program.** Listing `git` makes `git status` ask. That is the
  trade: the list is a preference, and a program's safe and unsafe invocations are
  indistinguishable at this level.
- **What this does not buy.** An *approved* `python3 -c …` still runs unconfined with the
  user's uid; `git -c core.pager=sh log` still runs silently if `git` is not listed; a
  program not on any list still asks `shell-other`. The only thing that closes the class
  is per-call OS confinement (`bwrap`, `nsjail`, seccomp, a container per call), which
  ADR-0027 §8 deferred and which remains a separate design.
- The five documents that name the schema (README, ADR-0027, the spec, the design, the model)
  are kept true in the same change; `docs/specs/host-access-sidecar.md` gains **L11** so the law is
  a row in the invariant table, not a paragraph.
