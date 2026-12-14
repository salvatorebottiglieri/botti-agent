# Cortex (`botti-agent`)

<p align="center">
  <img src="assets/cortex-mascot-thinking.png" alt="Cortex — the proactive agent mascot" width="340">
</p>

**A from-scratch agent harness in Python** — an agent runtime with an explicit
plan → act → verify loop, a decoupled event bus, trustworthy memory, an
extensible tool registry, and distributed sensor agents. Not a prompt-chaining
script: the machine underneath one.

> **Vision:** the system should be like water flowing into a river — no rigid
> boundaries, modules emerge and cooperate as the flow requires. An ecosystem of
> modules, not a single agent entity.

---

## The agentic loop

The heart of the system is an explicit **Think → Act → Observe → Respond** cycle.
An `AgentLoop` orchestrates three components, each injected so it can be tested in
isolation:

```
┌──────────────┐
│   RECEIVE    │  ← user message or background goal
└──────┬───────┘
       ▼
┌──────────────┐
│   CONTEXT    │  ← ContextBuilder: history + trusted facts + tool schemas + ambient
└──────┬───────┘
       ▼
┌──────────────┐     ┌─────────────┐
│    THINK     │────►│    ACT      │  ← LoopExecutor: run tools (seq/parallel),
│  (Reasoner)  │     │  (Tools)    │    feed results — including errors — back
└──────┬───────┘     └──────▲──────┘
       │   Decision         │ tool calls
       │   ┌────────────────┘
       ▼   ▼
┌──────────────┐
│   RESPOND    │  ← final response, or loop again
└──────────────┘
```

- **`ContextBuilder`** assembles the reasoning context every turn: recent
  conversation, relevant facts from memory, available tool schemas, and ambient
  signals (time, location).
- **`Reasoner`** turns LLM output into a **typed `Decision`** — `RESPOND`,
  `EXECUTE_TOOLS`, or `ASK_QUESTION` — so malformed model output fails loudly
  instead of silently corrupting the loop.
- **`LoopExecutor`** runs tool calls sequentially or in parallel (with a
  concurrency cap), emits an event per call for monitoring, and returns results —
  errors included — as observations for the next turn.

Source: [`src/cortex/agentic/`](src/cortex/agentic/) —
`loop.py`, `reasoner.py`, `executor.py`, `context_builder.py`.

## Two operating modes, one loop

- **Chat** — interactive, multi-turn; may use zero tools; terminates when the
  reasoner returns text.
- **Goals** — long-running background tasks that run across many iterations and
  can be **paused and resumed**.

See [`docs/specs/agentic-loop.md`](docs/specs/agentic-loop.md) for the full design.

## What makes it a harness, not a demo

- **Extensible tool registry** — capabilities are added to a registry; the core
  loop never changes to gain a new tool.
- **Event bus ("The River")** — modules never call each other directly. They
  communicate through an asyncio event bus with **salience filtering**, which
  keeps the system decoupled and observable. See
  [`docs/specs/architecture.md`](docs/specs/architecture.md).
- **Reliability designed in, not bolted on:**
  - bounded iterations with a `MaxIterationsError` (chat ≤ 20, goals ≤ 100) —
    no runaway loops
  - a **circuit breaker** ([ADR-0009](docs/adr/0009-circuit-breaker.md))
  - **typed reasoner parsing** ([ADR-0005](docs/adr/0005-typed-reasoner-parsing.md))
  - per-call event emission for monitoring and tracing
- **Trustworthy memory** — a dedicated memory service exposes facts as ambient
  context; a learning module turns events into patterns over time.
- **Distributed sensor agents ("minions")** — organs that stream real-world data
  (battery, network, screen, keyboard) over **MQTT with encrypted events**.
  `laptop-minion/` is a full sub-package with its own tests.

## Host access (optional)

Meta tools are **deny-by-default**: only the names in `TOOLS_ALLOW` are
registered, and the default set is read-only — `file_read`, `grep`, `ask_user`.
The `tools: allow:` section of `config.yaml` sets the same list and is an
equivalent knob (the environment wins). `shell` and `file_write` are not
advertised until you opt in: `TOOLS_ALLOW=file_read,grep,ask_user,shell`. An
unknown name aborts startup.

That list decides *which tools the model is offered*; it cannot reach your real
folders, because the container mounts no user data and `file_read` resolves paths
inside the container. To let Cortex act on your files, the four filesystem tools
run on the host through `cortex-host-access`
([ADR-0027](docs/adr/0027-host-access-sidecar.md)) — a small process with your
identity that enforces a policy only you own. Three steps:

1. **Write the policy** at `~/.config/cortex/access-policy.yaml`. Nothing on the
   host is reachable unless it is listed here, and a root marked
   `read_only: true` refuses every write, approvals included:

   ```yaml
   version: 1
   roots:
     - path: /home/you/projects/my-app
     - path: /home/you/Documents
       read_only: true
   shell_allowlist: [git, ls, cat, rg, ruff]
   shell_exec: [python3, pytest]     # runs other code: every call asks you
   require_consent: [write, delete, shell-other]
   ```

   `shell_allowlist` is a grant to the *program*, arguments included — an allowlisted `cat`
   reads what you can read. `shell_exec` names the programs whose arguments (or workspace)
   are themselves code: `python3`, `pytest`, `node`, `make`. Every call of one of those asks
   you, allowlisted or not, because the first token would otherwise hide the payload
   (`python3 -c …`, `pytest` reading a `conftest.py` that a write just created). Nothing on
   the host is confined at the OS level: an approved command runs as you, with no sandbox
   ([ADR-0027](docs/adr/0027-host-access-sidecar.md) §8,
   [ADR-0033](docs/adr/0033-shell-exec-list.md)).

2. **Start the sidecar**: `cortex-host-access`. It serves on
   `$XDG_RUNTIME_DIR/cortex/access.sock` (or `127.0.0.1:8787` with `--tcp`),
   creates `~/.config/cortex/access-token` on first start, and appends every
   decision — with the canonical path or the exact command, and why — to
   `~/.local/state/cortex/access-audit.jsonl` (`$XDG_STATE_HOME/cortex/` when it
   is set). The trail is deliberately not under `~/.local/share/cortex`: that
   directory is the safety store, mounted read-write into the container, and a
   trail the container can rewrite is not evidence. Without a policy file it
   answers `503` and nothing executes. Compose's one-shot `access-paths`
   creates `~/.config/cortex/access-token` (mode 0600) and the socket directory
   before the app starts, so the sidecar and the container share the file
   whichever runs first (the one-shot hands it to `UID_ARG`/`GID_ARG`, the user
   compose runs the app as — `.env.example` says how to set them). A checkout a
   missing token left broken — a root-owned directory where the file belongs —
   heals on the next `docker compose up`; if that directory holds something,
   `up` says so and stops.

3. **Turn it on in the container**: set `ACCESS_ENABLED=true` (in `.env` or the
   environment) and restart. Compose mounts the socket directory and the token
   file read-only; the policy is never mounted.

When a call needs consent the chat asks, and you answer **approve**, **approve
for this session**, or **deny**. Approve runs that exact call and nothing else;
approve for this session covers the same command or path for the rest of the
session; deny returns `permission denied`. Nothing of the halted round runs
before you answer, and an unanswered approval expires into a denial.

`shell_allowlist` is a grant: an allowlisted program runs as you, with your own
rights over all your files — the policy constrains the paths the tools receive,
not what a granted program does with its arguments — so list only programs you
are happy to run unattended. This is policy and consent, not OS confinement;
the Unix socket (or a `127.0.0.1` port) is the entire network surface.

## Design decisions (ADRs)

Every non-obvious call is written down with its rationale in
[`docs/adr/`](docs/adr/) — this is where the trade-offs live. Current subsystem
contracts live in [`docs/specs/`](docs/specs/) (architecture, agentic loop,
evidence, rules, minions, eval, trace, safety net).

| ADR | Decision |
|-----|----------|
| [0002](docs/adr/0002-async-generator-as-streaming-seam.md) | Async generator as the streaming seam |
| [0003](docs/adr/0003-split-memory-service.md) | Split the memory service |
| [0004](docs/adr/0004-persistent-goals.md) | Persistent, resumable goals |
| [0005](docs/adr/0005-typed-reasoner-parsing.md) | Typed reasoner parsing |
| [0008](docs/adr/0008-embedding-semantic-search.md) | Embedding-based semantic fact search |
| [0009](docs/adr/0009-circuit-breaker.md) | Circuit breaker for resilience |
| [0010](docs/adr/0010-per-module-config.md) | Per-module configuration |
| [0011](docs/adr/0011-public-get-or-create-session.md) | Public get_or_create_session on InteractionService |
| [0012](docs/adr/0012-system-invariants.md) | System invariants — CircuitBreaker + SessionPolicy |
| [0018](docs/adr/0018-ask-user-tool-and-token-streaming.md) | ask_user tool + token streaming (refines 0002, supersedes 0005's `[QUESTION]`) |
| [0020](docs/adr/0020-learned-rules.md) | Learned rules — staged, scored by outcome |
| [0021](docs/adr/0021-safety-net.md) | Safety net — external backups, fail-closed migrations, deny-list shell guard |
| [0027](docs/adr/0027-host-access-sidecar.md) | Host access sidecar — policy and consent at a process boundary |
| [0029](docs/adr/0029-access-paths-init.md) | Access paths prepared by a one-shot, not a compose profile |
| [0032](docs/adr/0032-flutter-mobile-client.md) | A Flutter Android client — a consumer, nothing more |

(Full list, 0001–0032, in the folder.)

## Architecture at a glance

```
INPUT SOURCES  ──►  Event Bus ("The River")  ──►  Modules
 • chat/tools/goals      asyncio queue,          interaction · memory · learning
 • minions (MQTT,        salience-filtered       tools · execution · sessions
   encrypted events)                             agentic (the loop) · llm · api
```

Modules live under [`src/cortex/`](src/cortex/): `agentic`, `events`, `memory`,
`tools`, `execution`, `interaction`, `sessions`, `services`, `llm`, `minions`,
`api`, `db`.

## Tech

Python · Pydantic · AsyncIO · PostgreSQL · FastAPI · MQTT · Docker
(multi-container). LLM provider is pluggable (OpenAI by default; configured in
`config.yaml`).

## Running it

```bash
cp .env.example .env            # set OPENAI_API_KEY and secrets
# adjust config.yaml for DB / LLM / MQTT / per-module settings
docker compose up -d --build    # Postgres + broker + app
```

The API serves on `:8000`. See `config.yaml` for database, LLM, MQTT, and
per-module settings.

### On your phone

The Android client in [`mobile/`](mobile/) puts the same turn in your hand:
text arriving, the tool calls between the text runs, the consent card that
halts the loop — plus sessions, goals and a per-component health screen.

```bash
cd mobile
flutter pub get
flutter run                      # a connected device or emulator
flutter build apk --release      # build/app/outputs/flutter-apk/app-release.apk
```

Or skip the build: the `mobile-v*` releases carry an installable APK, and
[`mobile/README.md`](mobile/README.md) has the phone's three steps.

Pair once: the address of your Cortex and a token from `cortex token:create`.
On the same Wi-Fi that is the LAN address and port (e.g. `http://192.168.1.10:8000`);
elsewhere put both machines on a tailnet and use the tailnet address
(`http://100.x.y.z:8000`). "Test
connection" reads `/health` and lists each component before anything is
saved; the token goes to the device keystore, the address to shared
preferences, and Unpair deletes both. The wire rules, the design system and
what the app deliberately does not own are in
[`docs/specs/mobile-app.md`](docs/specs/mobile-app.md) and
[ADR-0032](docs/adr/0032-flutter-mobile-client.md).

---

> Cortex is a personal system — not something serving millions of tool calls a
> day. But it's built at the depth where every hard call is mine to make and
> defend: the loop, the event system, memory and learning, the tool registry, the
> minion protocol, and the tests.
