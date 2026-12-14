# Program Design — host access sidecar (#120)

_CLASSIFY: new process at an existing seam (`ToolExecutor`) plus one deliberate loop halt._

Feature: `host-access-sidecar` · Tracker: #120 · Branch: `feat-120-host-access-sidecar`
Spec: `docs/specs/host-access-sidecar.md` · Tickets: #202, #203, #204, #205

## Why

`DefaultToolExecutor` runs the four filesystem tools inside the container, against the container's
filesystem, as root. The sidecar moves execution to a host process that owns a deny-by-default
policy, and leaves everything above the executor seam untouched: the tool definitions, the
`ToolCall`/`ToolResult` vocabulary, and the loop's event stream (bar the one new event consent
needs).

## Shape

Three code homes, one law each (`## System Architecture` of the spec has the table):

- `cortex.shared.access` — the wire vocabulary (`AccessRequest`, `AccessResponse`, `AccessStatus`,
  `ConsentGrant`, `ConsentScope`, `ConsentDecision`, `PROTOCOL_VERSION`, `ACCESS_TOOLS`,
  `CONSENT_CONTROL`, `parse_consent_reply`). `shared` imports no module, so the container and the
  host can both speak it without the container learning anything about the policy.
- `cortex.tools.access_client` — `SidecarToolExecutor(ToolExecutor)`. Remote tools go over the
  socket, the rest (`ask_user`) go to the local executor. It remembers the pending call per session
  and is the `ConsentGate` the loop asks. It names no policy, token or audit path: the paths come
  from its constructor.
- `cortex.hostaccess` — the host process: `policy` (load + `decide`), `service`
  (`AccessService.handle`: policy → consent → execute → audit), `audit`, `server` (FastAPI on a
  Unix socket, bearer token) and `__main__` (the `cortex-host-access` entry point).

The loop gains `ConsentRequestedEvent` and one private step, `_consent_turn`, which resolves a
pending consent before the reasoner runs. Nothing else in the loop changes: the executor still
returns a `ToolResult`.

## Call stack

```diff
 AgentLoop.stream_chat(session_id, user_message)
+  _consent_turn(session_id, user_message)        # only when a consent is pending
+    ConsentGate.pending_consent(session_id)
+    parse_consent_reply(user_message)
+    ConsentGate.resolve_consent(session_id, decision)
+      SidecarToolExecutor.resolve_consent(...)
+        _send_request(AccessRequest(consent=ConsentGrant(...)))
+          httpx.AsyncClient.post("/v1/execute")
   for iteration in …:
     Decision(EXECUTE_TOOLS)
       LoopExecutor.execute_single(call)
         SidecarToolExecutor.execute(call)
+          _send_request(AccessRequest(consent=None))
+            httpx.AsyncClient.post("/v1/execute")
+              AccessService.handle(request)
+                load_policy(path)
+                decide(policy, tool, args)
+                AuditLog.record(decision)
+                tool.execute(args)                    # the host's own FileReadTool, …
+          if result.control == "consent_required":
+            yield ConsentRequestedEvent(…); persist nothing; done; return
         DefaultToolExecutor.execute(call)              # non-remote tools, unchanged
```

## File tree

```diff
 src/cortex
+  ├── shared/access.py             # NEW — wire vocabulary, consent decisions, the control token
+  ├── hostaccess/__init__.py       # NEW — the host module's door
+  ├── hostaccess/policy.py         # NEW — policy file, canonicalisation, the decision
+  ├── hostaccess/service.py        # NEW — policy → consent → execute → audit
+  ├── hostaccess/audit.py          # NEW — host-side JSONL trail
+  ├── hostaccess/server.py         # NEW — FastAPI app + uvicorn on a Unix socket
+  ├── hostaccess/__main__.py       # NEW — `cortex-host-access` argv and startup
~  ├── tools/interfaces.py         # MODIFIED — ToolCall.session_id (optional)
~  ├── tools/access_client.py      # NEW — SidecarToolExecutor, pending consent, ConsentGate
~  ├── tools/__init__.py           # MODIFIED — publish the client through the door
~  ├── agentic/loop.py             # MODIFIED — consent halt, _consent_turn, session stamp
~  ├── agentic/consent.py          # NEW — ConsentGate/PendingConsent protocol vocabulary
~  ├── shared/loop_events.py       # MODIFIED — ConsentRequestedEvent + the vocabulary docstring
~  ├── api/routes/chat.py          # MODIFIED — the `consent_requested` SSE frame
~  ├── config/access.py            # NEW — HostAccessSettings (ACCESS_*)
~  ├── config/models.py            # MODIFIED — the new slice in Settings
~  └── main.py                     # MODIFIED — wire the sidecar executor when enabled
 pyproject.toml                    # MODIFIED — layers + forbidden + protected contracts, script
 tests/unit
+  ├── hostaccess/__init__.py       # NEW
+  ├── hostaccess/test_policy.py    # NEW — canonicalisation, roots, read-only, shell, consent
+  ├── hostaccess/test_service.py   # NEW — the envelope in, the envelope out, the audit line
+  ├── hostaccess/test_server.py    # NEW — a real Unix socket round trip, 401/422/503
+  ├── hostaccess/test_audit.py     # NEW — one line per decision
+  ├── test_access_client.py        # NEW — status mapping, pending consent, unreachable
+  ├── test_access_boundary.py      # NEW — the container never imports the host side
+  ├── agentic/test_loop_consent.py # NEW — halt, approve, deny, expiry
+  ├── agentic/test_loop_events.py  # MODIFIED — the vocabulary gains consent_requested
+  └── test_main_wiring.py          # MODIFIED — the five definitions survive the swap
~ Dockerfile · docker-compose.yml  # MODIFIED — non-root, caps, read-only rootfs, the mounts
 docs
+  ├── adr/0027-host-access-sidecar.md
+  └── models/host-access-sidecar.md
```

## Type signatures

```python
# src/cortex/shared/access.py
PROTOCOL_VERSION: int = 1
ACCESS_TOOLS: tuple[str, ...] = ("file_read", "file_write", "grep", "shell")
CONSENT_CONTROL: str = "consent_required"

class AccessStatus(StrEnum): OK = "ok"; DENIED = "denied"; CONSENT_REQUIRED = "consent_required"; ERROR = "error"

class ConsentScope(StrEnum): CALL = "call"; SESSION = "session"

class ConsentDecision(StrEnum): APPROVE = "approve"; DENY = "deny"; APPROVE_SESSION = "approve_session"

@dataclass(frozen=True, slots=True)
class ConsentGrant:
    scope: ConsentScope
    call_id: str

@dataclass(frozen=True, slots=True)
class AccessRequest:
    session_id: str
    tool: str
    call_id: str
    args: dict[str, Any] = field(default_factory=dict)
    consent: ConsentGrant | None = None
    version: int = PROTOCOL_VERSION
    def to_dict(self) -> dict[str, Any]: ...
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AccessRequest": ...

@dataclass(frozen=True, slots=True)
class AccessResponse:
    status: AccessStatus
    output: str | None = None
    reason: str | None = None
    execution_time_ms: float | None = None
    def to_dict(self) -> dict[str, Any]: ...
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AccessResponse": ...

CONSENT_OPTIONS: tuple[str, ...] = ("approve", "approve for this session", "deny")

def parse_consent_reply(text: str) -> ConsentDecision | None: ...

# src/cortex/hostaccess/policy.py
class PolicyError(Exception): ...

@dataclass(frozen=True, slots=True)
class Root:
    path: Path
    read_only: bool = False

@dataclass(frozen=True, slots=True)
class AccessPolicy:
    roots: tuple[Root, ...]
    shell_allowlist: frozenset[str]
    require_consent: frozenset[str]
    shell_exec: frozenset[str] = frozenset()
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AccessPolicy": ...

@dataclass(frozen=True, slots=True)
class PolicyDecision:
    allowed: bool
    needs_consent: bool
    reason: str
    target: str
    category: str | None = None

def load_policy(path: Path) -> AccessPolicy: ...
def decide(policy: AccessPolicy, tool: str, args: Mapping[str, Any]) -> PolicyDecision: ...

# src/cortex/hostaccess/audit.py
@dataclass(frozen=True, slots=True)
class AuditRecord:
    session_id: str
    tool: str
    target: str
    decision: str
    reason: str = ""

class AuditLog:
    def __init__(self, path: Path | None) -> None: ...
    def record(self, record: AuditRecord) -> None: ...

# src/cortex/hostaccess/service.py
class AccessService:
    def __init__(self, policy_path: Path, tools: Mapping[str, Tool],
                 audit: AuditLog, clock: Callable[[], float] = time.time) -> None: ...
    async def handle(self, request: AccessRequest) -> AccessResponse: ...

# src/cortex/hostaccess/server.py
def create_access_app(service: AccessService, token: str) -> FastAPI: ...

# src/cortex/tools/access_client.py
@dataclass(frozen=True, slots=True)
class PendingConsent:
    session_id: UUID
    call: ToolCall
    question: str
    expires_at: float

class SidecarToolExecutor(ToolExecutor):
    def __init__(self, *, local: ToolExecutor, token: str, socket_path: str | None = None,
                 base_url: str | None = None, remote_tools: Collection[str] = ACCESS_TOOLS,
                 timeout: float = 30.0, consent_ttl_seconds: float = 900.0,
                 transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None: ...
    async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult: ...
    async def execute_many(self, tool_calls: list[ToolCall], *, timeout: int | None = None) -> list[ToolResult]: ...
    def pending_consent(self, session_id: UUID) -> PendingConsent | None: ...
    async def resolve_consent(self, session_id: UUID, decision: ConsentDecision) -> ToolResult | None: ...
    async def _send_request(self, request: AccessRequest, *, timeout: float | None = None) -> AccessResponse: ...

def read_token(path: str | Path) -> str: ...

# src/cortex/agentic/consent.py
class ConsentGate(Protocol):
    def pending_consent(self, session_id: UUID) -> PendingConsent | None: ...
    async def resolve_consent(self, session_id: UUID, decision: ConsentDecision) -> ToolResult | None: ...

# src/cortex/agentic/loop.py
class AgentLoop:
    def __init__(self, context_builder, reasoner, executor, event_bus=None,
                 session_repository=None, max_chat_iterations: int = 20,
                 max_goal_iterations: int = 100, now: Callable[[], float] = time.monotonic,
                 notices: PromotionNotices | None = None,
                 consent_gate: ConsentGate | None = None) -> None: ...
    async def _consent_turn(self, session_id: UUID, user_message: str, messages: list[Message] | None = None) -> list[LoopEvent]: ...

# src/cortex/serverless/… — not applicable; the sidecar's argv lives in __main__.main
def main(argv: Sequence[str] | None = None) -> int: ...   # src/cortex/hostaccess/__main__.py
```

## Premises

- **Premise**: the loop can carry a halt without a new state machine — the `ask_user` halt is the
  precedent, and its `done`-then-return shape is what consent reuses.
  - verdict: confirmed
  - evidence: `src/cortex/agentic/loop.py:288-330` (the ask_user short-circuit returns after the
    done event) and ADR-0018.
- **Premise**: `ToolResult.control` is the existing channel for "stop iterating", so consent needs no
  new `ToolResult` field.
  - verdict: confirmed
  - evidence: `src/cortex/tools/interfaces.py` (`control: str | None`) and
    `src/cortex/tools/meta/ask_user.py` (`ASK_USER_CONTROL`).
- **Premise**: `httpx` can reach a Unix socket, so the client needs no new dependency.
  - verdict: confirmed
  - evidence: `httpx.AsyncHTTPTransport(uds=…)`, httpx already in `pyproject.toml` dependencies;
    proven by `tests/unit/hostaccess/test_server.py` against a real socket.
- **Premise**: the container image can import `cortex.tools` without pulling the host module, so the
  forbidden contract is a real boundary and not a naming convention.
  - verdict: confirmed
  - evidence: `tests/unit/test_access_boundary.py` (`cortex.hostaccess` not in `sys.modules` after
    importing the container's tool surface).

## Decision — HTTP over the Unix socket with a bearer token

- **Choice**: the IPC is `POST /v1/execute` and `GET /v1/health` over a Unix socket (127.0.0.1 TCP
  fallback), HTTP/1.1 with `Authorization: Bearer <install token>`, and the envelope carried as the
  JSON body. `denied` and `consent_required` are 200 responses; 401/422/503 are protocol failures.
- **Alternatives rejected**: bare newline-delimited JSON frames on the socket — less code in the
  server, but it invents a framing nobody can curl and re-implements what httpx and uvicorn already
  do, and the issue's own contract is HTTP; a second gRPC/protobuf contract — a new dependency for
  four tools.
- **Consequences**: the sidecar is curl-able for debugging (`curl --unix-socket`), the token is the
  only secret it holds, and a policy failure has an obvious status (503) rather than a bespoke
  status string. The container needs the socket and the token mounted, nothing else.
- **Owner sign-off**: 2026-09-02 — "IPC contract: JSON over a Unix socket (or localhost TCP
  fallback) with a per-install bearer token; envelope `{version, session_id, tool, call_id, args}` →
  `{status: ok|denied|consent_required|error, …}`; timeouts on both sides." (issue #120
  § Implementation Decisions), reiterated 2026-12-09 — "voglio che tu faccia da orchestratore
  automatico dove possibile".

## Decision — the policy schema is the issue's, with `delete` as a real category

- **Choice**: `version`, `roots: [{path, read_only}]`, `shell_allowlist`, `shell_exec`,
  `require_consent` with the categories `write`, `delete`, `shell-other`. `delete` gates a shell command whose program is
  destructive (`rm`, `rmdir`, `shred`, `truncate`) even when the program is allowlisted. `shell_allowlist` authorises a **simple command only**: a string
  with a live metacharacter (`;` `&` `|` `$` backtick `<` `>` `(` `)` `{` `}` or a newline) is never
  allowed by it — it falls to the `shell-other` question, or to a denial when that category is off.
- **Alternatives rejected**: dropping `delete` because no tool deletes — the schema is the owner's
  and a hand-edited file that accepts a key it silently ignores is a trap; making every root
  explicit `read_only: false` — noisy for the common case.
- **Amendment (2026-12-14, #215, ADR-0033)**: `shell_exec` is one more additive key — the programs
  that run other code, which answer `consent_required` with category `shell-exec` even when the same
  program is on `shell_allowlist`. It was chosen over a per-program sub-command allowlist because
  that shape does nothing for `python3`/`pytest`/`node` and is incomplete for `git` (`-c`,
  `--exec-path`, `--ext-diff`, the pager). Granularity stays the program, so listing `git` would put
  `git status` behind a human too; the intended list is the interpreters and the test runner.
- **Consequences**: the schema is additive-only from here (a new key defaults, an unknown key is a
  `PolicyError` so a typo fails loudly at startup instead of widening access); the file is
  hand-edited, no CLI, no UI.
- **Owner sign-off**: 2026-09-02 — "Policy on the host: `~/.config/cortex/access-policy.yaml`
  (host-owned): `roots: [{path, read_only}]`, `shell_allowlist: [git, ls, cat, python3, …]`,
  `require_consent: write|delete|shell-other` toggles. The container never receives the policy; each
  request carries `session_id`, the sidecar resolves policy server-side." (issue #120
  § Implementation Decisions).

## Decision — consent halts the turn and the resume re-issues the exact call

- **Choice**: a `consent_required` result stops the round; nothing of that round is persisted; the
  executor keeps the exact `ToolCall` as the session's pending consent. The next turn resolves it
  before the reasoner runs: `approve` (and `approve_session`) re-sends that call with
  `consent={scope, call_id}`, persists the assistant tool-call message and its result, and the loop
  continues; `deny` persists a `permission denied` tool result; an expired pending is a denial; any
  other message leaves it pending. The vocabulary gains `consent_requested`, and the SSE adapter one
  frame.
- **Alternatives rejected**: returning the consent question as a normal tool result and letting the
  model re-issue the call — the model, not the human, would decide what is retried, and a
  prompt-injected model could re-form the command after an approval; persisting a placeholder tool
  result and appending the real one after approval — two `tool` messages for one `tool_call_id`,
  which OpenAI rejects; a second loop state machine — the `ask_user` halt already covers it.
- **Consequences**: one new `LoopEvent` (trace and SSE vocabulary), a pending consent with a TTL
  (900 s default), and one loop turn where the answer is parsed by the loop, not the reasoner. The
  cost of a halt is that the round is re-issued, never partially persisted.
- **Owner sign-off**: 2026-09-02 — "Consent = new loop halt, reusing ask_user UX: when a tool call
  needs consent, the executor (not the model) raises a consent gate; the loop yields a
  `ConsentRequestedEvent` (new event type alongside the ADR-0002 vocabulary) and pauses the turn; the
  user answers in the chat UI (approve / deny / allow-for-session); on approve the exact pending call
  resumes; on deny it returns a `permission denied` tool result. Consent state is per-session,
  host-side." (issue #120 § Implementation Decisions).

## Decision — `ACCESS_ENABLED` defaults to off

- **Choice**: `HostAccessSettings.enabled` (env `ACCESS_ENABLED`) defaults to `false`. Off, `main.py`
  wires `DefaultToolExecutor` exactly as today; on, the four filesystem tools go to the sidecar.
- **Alternatives rejected**: on by default — every existing deployment would start answering
  "access sidecar unreachable" for `file_read` on upgrade, a regression the issue does not ask for;
  removing the local executor entirely — the eval sandbox and the tests still use it.
- **Consequences**: one more config key in an existing slice pattern (`ACCESS_*`), and a deployment
  that wants host access must set it. Turning it on **without a readable token file fails startup
  loudly** (`read_token` raises): an enabled deployment that cannot authenticate must not silently
  run every filesystem tool into "unreachable" results. The switch cannot widen what the *policy*
  allows: off is the current behaviour, on is the policy's answer.
- **Owner sign-off**: 2026-09-02 — "The Dockerized Cortex keeps running the LLM loop, but the four
  filesystem tools execute on the HOST" and 2026-12-09 — "Deny by default. Nothing on the host is
  reachable unless the host-side policy allows it or the user consents per call." (issue #120
  § Solution; the session brief of 2026-12-09).

## External fixtures

None: the tests build their own temp roots, their own policy files and their own fake transport.
The one external contract — the HTTP envelope — is exercised against the real server on a real Unix
socket, so no captured sample stands in for it.

```json design
{
  "feature": "host-access-sidecar",
  "call_stack": {
    "name": "AgentLoop.stream_chat",
    "children": [
      {"name": "AgentLoop._consent_turn", "note": "resolves a pending consent before the reasoner", "children": [
        {"name": "ConsentGate.resolve_consent", "note": "Protocol", "children": [
          {"name": "SidecarToolExecutor.resolve_consent", "children": [
            {"name": "SidecarToolExecutor._send_request", "children": []}
          ]}
        ]}
      ]},
      {"name": "SidecarToolExecutor.execute", "children": [
        {"name": "SidecarToolExecutor._send_request", "children": [
          {"name": "AccessService.handle", "children": [
            {"name": "load_policy", "children": []},
            {"name": "decide", "children": []},
            {"name": "AuditLog.record", "children": []}
          ]}
        ]}
      ]},
      {"name": "create_access_app", "note": "the sidecar's route", "children": [
        {"name": "AccessService.handle", "children": []}
      ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "src/cortex/shared/access.py", "note": "wire vocabulary both processes speak"},
    {"kind": "add", "path": "src/cortex/hostaccess/policy.py", "note": "policy file, canonicalisation, the decision"},
    {"kind": "add", "path": "src/cortex/hostaccess/service.py", "note": "policy -> consent -> execute -> audit"},
    {"kind": "add", "path": "src/cortex/hostaccess/audit.py", "note": "host-side JSONL trail"},
    {"kind": "add", "path": "src/cortex/hostaccess/server.py", "note": "FastAPI app, bearer token"},
    {"kind": "add", "path": "src/cortex/hostaccess/__main__.py", "note": "cortex-host-access entry point"},
    {"kind": "add", "path": "src/cortex/tools/access_client.py", "note": "SidecarToolExecutor + pending consent"},
    {"kind": "add", "path": "src/cortex/agentic/consent.py", "note": "ConsentGate protocol"},
    {"kind": "add", "path": "src/cortex/config/access.py", "note": "ACCESS_* settings slice"},
    {"kind": "mod", "path": "src/cortex/tools/interfaces.py", "note": "ToolCall.session_id"},
    {"kind": "mod", "path": "src/cortex/agentic/loop.py", "note": "consent halt and resume"},
    {"kind": "mod", "path": "src/cortex/shared/loop_events.py", "note": "ConsentRequestedEvent"},
    {"kind": "mod", "path": "src/cortex/api/routes/chat.py", "note": "consent_requested SSE frame"},
    {"kind": "mod", "path": "src/cortex/main.py", "note": "wire the sidecar executor"},
    {"kind": "mod", "path": "pyproject.toml", "note": "layers/forbidden/protected contracts, script"},
    {"kind": "mod", "path": "Dockerfile", "note": "non-root, caps, read-only rootfs"},
    {"kind": "mod", "path": "docker-compose.yml", "note": "socket + token mounts, policy never mounted"}
  ],
  "signatures": [
    {
      "module": "src/cortex/shared/access.py",
      "language": "python",
      "code": "PROTOCOL_VERSION: int = 1\nACCESS_TOOLS: tuple[str, ...] = (\"file_read\", \"file_write\", \"grep\", \"shell\")\nCONSENT_CONTROL: str = \"consent_required\"\n\nclass AccessStatus(StrEnum):\n    OK = \"ok\"\n    DENIED = \"denied\"\n    CONSENT_REQUIRED = \"consent_required\"\n    ERROR = \"error\"\n\nclass ConsentScope(StrEnum):\n    CALL = \"call\"\n    SESSION = \"session\"\n\nclass ConsentDecision(StrEnum):\n    APPROVE = \"approve\"\n    DENY = \"deny\"\n    APPROVE_SESSION = \"approve_session\"\n\n@dataclass(frozen=True, slots=True)\nclass ConsentGrant:\n    scope: ConsentScope\n    call_id: str\n\n@dataclass(frozen=True, slots=True)\nclass AccessRequest:\n    session_id: str\n    tool: str\n    call_id: str\n    args: dict[str, Any] = field(default_factory=dict)\n    consent: ConsentGrant | None = None\n    version: int = PROTOCOL_VERSION\n\n    def to_dict(self) -> dict[str, Any]: ...\n\n    @classmethod\n    def from_dict(cls, data: dict[str, Any]) -> \"AccessRequest\": ...\n\n@dataclass(frozen=True, slots=True)\nclass AccessResponse:\n    status: AccessStatus\n    output: str | None = None\n    reason: str | None = None\n    execution_time_ms: float | None = None\n\n    def to_dict(self) -> dict[str, Any]: ...\n\n    @classmethod\n    def from_dict(cls, data: dict[str, Any]) -> \"AccessResponse\": ...\n\nCONSENT_OPTIONS: tuple[str, ...] = (\"approve\", \"approve for this session\", \"deny\")\n\ndef parse_consent_reply(text: str) -> ConsentDecision | None: ..."
    },
    {
      "module": "src/cortex/hostaccess/policy.py",
      "language": "python",
      "code": "class PolicyError(Exception): ...\n\n@dataclass(frozen=True, slots=True)\nclass Root:\n    path: Path\n    read_only: bool = False\n\n@dataclass(frozen=True, slots=True)\nclass AccessPolicy:\n    roots: tuple[Root, ...]\n    shell_allowlist: frozenset[str]\n    require_consent: frozenset[str]\n\n    @classmethod\n    def from_dict(cls, data: dict[str, Any]) -> \"AccessPolicy\": ...\n\n@dataclass(frozen=True, slots=True)\nclass PolicyDecision:\n    allowed: bool\n    needs_consent: bool\n    reason: str\n    target: str\n    category: str | None = None\n\ndef load_policy(path: Path) -> AccessPolicy: ...\n\ndef decide(policy: AccessPolicy, tool: str, args: Mapping[str, Any]) -> PolicyDecision: ..."
    },
    {
      "module": "src/cortex/hostaccess/audit.py",
      "language": "python",
      "code": "@dataclass(frozen=True, slots=True)\nclass AuditRecord:\n    session_id: str\n    tool: str\n    target: str\n    decision: str\n    reason: str = \"\"\n\nclass AuditLog:\n    def __init__(self, path: Path | None) -> None: ...\n\n    def record(self, record: AuditRecord) -> None: ..."
    },
    {
      "module": "src/cortex/hostaccess/service.py",
      "language": "python",
      "code": "class AccessService:\n    def __init__(self, policy_path: Path, tools: Mapping[str, Tool], audit: AuditLog, clock: Callable[[], float] = time.time) -> None: ...\n\n    async def handle(self, request: AccessRequest) -> AccessResponse: ..."
    },
    {
      "module": "src/cortex/hostaccess/server.py",
      "language": "python",
      "code": "def create_access_app(service: AccessService, token: str) -> FastAPI: ..."
    },
    {
      "module": "src/cortex/hostaccess/__main__.py",
      "language": "python",
      "code": "def main(argv: Sequence[str] | None = None) -> int: ..."
    },
    {
      "module": "src/cortex/tools/access_client.py",
      "language": "python",
      "code": "@dataclass(frozen=True, slots=True)\nclass PendingConsent:\n    session_id: UUID\n    call: ToolCall\n    question: str\n    expires_at: float\n\nclass SidecarToolExecutor(ToolExecutor):\n    def __init__(self, *, local: ToolExecutor, token: str, socket_path: str | None = None, base_url: str | None = None, remote_tools: Collection[str] = ACCESS_TOOLS, timeout: float = 30.0, consent_ttl_seconds: float = 900.0, transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], float] = time.monotonic) -> None: ...\n\n    async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult: ...\n\n    async def execute_many(self, tool_calls: list[ToolCall], *, timeout: int | None = None) -> list[ToolResult]: ...\n\n    def pending_consent(self, session_id: UUID) -> PendingConsent | None: ...\n\n    async def resolve_consent(self, session_id: UUID, decision: ConsentDecision) -> ToolResult | None: ...\n\n    async def _send_request(self, request: AccessRequest, *, timeout: float | None = None) -> AccessResponse: ...\n\ndef read_token(path: str | Path) -> str: ..."
    },
    {
      "module": "src/cortex/agentic/consent.py",
      "language": "python",
      "code": "class ConsentGate(Protocol):\n    def pending_consent(self, session_id: UUID) -> Any: ...\n\n    async def resolve_consent(self, session_id: UUID, decision: ConsentDecision) -> ToolResult | None: ..."
    },
    {
      "module": "src/cortex/agentic/loop.py",
      "language": "python",
      "code": "class AgentLoop:\n    def __init__(self, context_builder: ContextBuilder, reasoner: Reasoner, executor: LoopExecutor, event_bus: EventBus | None = None, session_repository: SessionRepository | None = None, max_chat_iterations: int = 20, max_goal_iterations: int = 100, now: Callable[[], float] = time.monotonic, notices: PromotionNotices | None = None, consent_gate: ConsentGate | None = None) -> None: ...\n\n    async def _consent_turn(self, session_id: UUID, user_message: str, messages: list[Message] | None = None) -> list[LoopEvent]: ...\n\n    async def stream_chat(self, session_id: UUID, user_message: str, *, max_iterations: int | None = None, stream: bool = False) -> AsyncGenerator[LoopEvent, None]: ..."
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "policy.load_policy", "module": "src/cortex/hostaccess/policy.py", "kind": "add"},
      {"id": "policy.decide", "module": "src/cortex/hostaccess/policy.py", "kind": "add"},
      {"id": "audit.AuditLog.record", "module": "src/cortex/hostaccess/audit.py", "kind": "add"},
      {"id": "service.AccessService.handle", "module": "src/cortex/hostaccess/service.py", "kind": "add"},
      {"id": "server.create_access_app", "module": "src/cortex/hostaccess/server.py", "kind": "add"},
      {"id": "access_client.SidecarToolExecutor.execute", "module": "src/cortex/tools/access_client.py", "kind": "add"},
      {"id": "access_client.SidecarToolExecutor.resolve_consent", "module": "src/cortex/tools/access_client.py", "kind": "add"},
      {"id": "access_client.SidecarToolExecutor._send_request", "module": "src/cortex/tools/access_client.py", "kind": "add"},
      {"id": "loop.AgentLoop._consent_turn", "module": "src/cortex/agentic/loop.py", "kind": "add"},
      {"id": "loop.AgentLoop.stream_chat", "module": "src/cortex/agentic/loop.py", "kind": "mod"}
    ],
    "edges": [
      {"from": "server.create_access_app", "to": "service.AccessService.handle"},
      {"from": "service.AccessService.handle", "to": "policy.load_policy"},
      {"from": "service.AccessService.handle", "to": "policy.decide"},
      {"from": "service.AccessService.handle", "to": "audit.AuditLog.record"},
      {"from": "access_client.SidecarToolExecutor.execute", "to": "access_client.SidecarToolExecutor._send_request"},
      {"from": "access_client.SidecarToolExecutor.resolve_consent", "to": "access_client.SidecarToolExecutor._send_request"},
      {"from": "loop.AgentLoop.stream_chat", "to": "loop.AgentLoop._consent_turn"},
      {"from": "access_client.SidecarToolExecutor._send_request", "to": "service.AccessService.handle"},
      {"from": "loop.AgentLoop._consent_turn", "to": "access_client.SidecarToolExecutor.resolve_consent"}
    ]
  },
  "contracts": [
    {
      "site": "server.create_access_app",
      "callee": "service.AccessService.handle",
      "exits": [
        {"kind": "returns", "type": "AccessResponse", "handled_at": "src/cortex/hostaccess/server.py: the route serialises it as JSON with status 200"},
        {"kind": "absent", "type": "AccessResponse never", "handled_at": "handle always returns a response; the only absence is a malformed envelope, refused before the call"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/hostaccess/service.py: handle catches every tool exception into status=error"},
        {"kind": "effect", "type": "the request may execute a tool on the host", "handled_at": null}
      ],
      "residual": "the route is ASGI: an unforeseen exception from uvicorn's layer is a 500 the client maps to the unreachable result, never to a tool success"
    },
    {
      "site": "service.AccessService.handle",
      "callee": "policy.load_policy",
      "exits": [
        {"kind": "returns", "type": "AccessPolicy", "handled_at": "src/cortex/hostaccess/service.py: from_dict on the loaded YAML"},
        {"kind": "absent", "type": "PolicyError", "handled_at": "src/cortex/hostaccess/server.py: the route catches PolicyError and answers 503 with {status: error, reason}"},
        {"kind": "raises", "type": "PolicyError on an unknown key or a relative root", "handled_at": "src/cortex/hostaccess/service.py: same 503 path, nothing executes"},
        {"kind": "effect", "type": "reads the policy file on every request", "handled_at": null}
      ],
      "residual": "pathlib and PyYAML raise OSError/UnicodeDecodeError/yaml.YAMLError; load_policy wraps all of them in PolicyError, so an unforeseen subclass still fails closed"
    },
    {
      "site": "service.AccessService.handle",
      "callee": "policy.decide",
      "exits": [
        {"kind": "returns", "type": "PolicyDecision", "handled_at": "src/cortex/hostaccess/service.py: allowed / needs_consent / denied branch"},
        {"kind": "absent", "type": "PolicyDecision never", "handled_at": "decide is total: an unknown tool is a denial, not an absence"},
        {"kind": "raises", "type": "ValueError on a malformed path", "handled_at": "src/cortex/hostaccess/policy.py: the path helpers catch ValueError and deny"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ],
      "residual": "decide touches no I/O beyond the filesystem metadata resolve() reads; any OSError it did not foresee is caught by handle and answered status=error"
    },
    {
      "site": "service.AccessService.handle",
      "callee": "audit.AuditLog.record",
      "exits": [
        {"kind": "returns", "type": "None", "handled_at": "src/cortex/hostaccess/service.py: one line per decision, written before the response"},
        {"kind": "absent", "type": "a disabled audit log (path None)", "handled_at": "src/cortex/hostaccess/audit.py: record is a no-op without a path"},
        {"kind": "raises", "type": "OSError", "handled_at": "src/cortex/hostaccess/audit.py: record swallows and logs it, the decision still answers"},
        {"kind": "effect", "type": "appends one JSONL line", "handled_at": null}
      ],
      "residual": "an unforeseen write failure is caught by record and logged (widened to Exception), so a failure of the trail cannot turn a decision into a 500"
    },
    {
      "site": "access_client.SidecarToolExecutor.execute",
      "callee": "access_client.SidecarToolExecutor._send_request",
      "exits": [
        {"kind": "returns", "type": "AccessResponse", "handled_at": "src/cortex/tools/access_client.py: the status maps to a ToolResult"},
        {"kind": "absent", "type": "ToolResult instead of an AccessResponse", "handled_at": "src/cortex/tools/access_client.py: a dead socket, a timeout and a 5xx return ToolResult(success=False, error=\"access sidecar unreachable\")"},
        {"kind": "raises", "type": "httpx.HTTPError", "handled_at": "src/cortex/tools/access_client.py: caught, mapped to the unreachable result, never propagated"},
        {"kind": "effect", "type": "one IPC request", "handled_at": null}
      ]
    },
    {
      "site": "access_client.SidecarToolExecutor.resolve_consent",
      "callee": "access_client.SidecarToolExecutor._send_request",
      "exits": [
        {"kind": "returns", "type": "AccessResponse", "handled_at": "src/cortex/tools/access_client.py: mapped to the executed call's ToolResult"},
        {"kind": "absent", "type": "None (no pending consent)", "handled_at": "src/cortex/tools/access_client.py: resolve_consent returns None and the loop runs the model normally"},
        {"kind": "raises", "type": "httpx.HTTPError", "handled_at": "src/cortex/tools/access_client.py: same unreachable mapping as execute"},
        {"kind": "effect", "type": "one IPC request carrying the consent grant", "handled_at": null}
      ]
    },
    {
      "site": "access_client.SidecarToolExecutor._send_request",
      "callee": "service.AccessService.handle",
      "exits": [
        {"kind": "returns", "type": "AccessResponse decoded from the 200 body", "handled_at": "src/cortex/tools/access_client.py: AccessResponse.from_dict"},
        {"kind": "absent", "type": "the socket is missing", "handled_at": "src/cortex/tools/access_client.py: connect error becomes the unreachable result"},
        {"kind": "raises", "type": "httpx.HTTPError, KeyError on a malformed body", "handled_at": "src/cortex/tools/access_client.py: both caught, reported as a failed result"},
        {"kind": "effect", "type": "the host may execute a tool", "handled_at": null}
      ],
      "call": "httpx.AsyncClient.post(\"/v1/execute\", json=request.to_dict()) over an AF_UNIX transport",
      "residual": "httpx raises the ConnectError/ReadTimeout/HTTPStatusError family; the client maps every one of them to the unreachable result, so an unforeseen subclass still degrades to a failed ToolResult rather than an exception out of the loop"
    },
    {
      "site": "loop.AgentLoop.stream_chat",
      "callee": "loop.AgentLoop._consent_turn",
      "exits": [
        {"kind": "returns", "type": "list[LoopEvent]", "handled_at": "src/cortex/agentic/loop.py: yielded before the first iteration, then the loop continues"},
        {"kind": "absent", "type": "no pending consent", "handled_at": "src/cortex/agentic/loop.py: _consent_turn returns an empty list and the turn is a normal one"},
        {"kind": "raises", "type": "Exception from the gate", "handled_at": "src/cortex/agentic/loop.py: the gate's resolve is wrapped, a failure becomes a failed ToolResult"},
        {"kind": "effect", "type": "persists the resumed call and its result", "handled_at": null}
      ]
    },
    {
      "site": "loop.AgentLoop._consent_turn",
      "callee": "access_client.SidecarToolExecutor.resolve_consent",
      "exits": [
        {"kind": "returns", "type": "ToolResult | None", "handled_at": "src/cortex/agentic/loop.py: persisted and yielded as tool events, or ignored when None"},
        {"kind": "absent", "type": "None (no pending consent at all)", "handled_at": "src/cortex/agentic/loop.py: _consent_turn returns an empty list and the turn is a normal one. An expired pending is not None: it answers the permission-denied result, and since there is no call to name, no tool round is persisted before the model runs"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/agentic/loop.py: caught, turned into a failed ToolResult"},
        {"kind": "effect", "type": "the pending call is consumed", "handled_at": null}
      ],
      "call": "ConsentGate.resolve_consent(session_id, decision)",
      "residual": "the gate is a Protocol: an implementation may raise anything. _consent_turn wraps the call and answers a failed ToolResult, so the loop never sees the exception"
    }
  ]
}
```
