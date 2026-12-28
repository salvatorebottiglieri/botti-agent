# Program design — mobile offline cache and stream resume

> Not a source of truth: the behaviour is specified by issue #251,
> [`docs/specs/mobile-offline-resume.md`](../specs/mobile-offline-resume.md) and ADR-0034. This file
> owns only the shapes for the change and expires when the implementation lands.

Feature: `mobile-offline-resume` · Tracker: #251 · Branch: `feat-251-mobile-offline-resume`

## Why

A phone loses its network mid-answer and reopens to an empty app. Today Cortex keeps the
conversation only in memory and the only recovery is *Reconnect*, which resends the last user
message as a new turn — a duplicate user message, a second model run and possibly repeated tool
side effects. The spec and ADR-0034 decided a local history cache on the device and a server-side
turn buffer with a resume route. This design fixes the shapes: what is stored where, which
functions exist, who owns the frames, and what every call can return, be missing, raise or do.

## Shape (prose)

- **Server: one new file, `src/cortex/execution/turns.py`.** It owns `WireFrame(seq, event, data)`,
  `TurnStream(turn_id, frames)`, `NoResumableTurn`, `encode_frame` (the `LoopEvent` → wire name +
  payload mapping the chat route used to inline) and `TurnBuffer` — one turn per session, frames
  from seq 1, a lazy TTL of 10 minutes after the terminal frame and a cap of 2000 frames; `open`
  stores seq 1 as the `turn` frame and supersedes the session's previous buffer; a capped or
  expired buffer is not resumable (`replay` raises `NoResumableTurn`) while attached followers
  still get live frames. `cortex.execution.__init__` publishes the four names; `pyproject.toml`
  adds the protected contract keeping `cortex.execution.turns` and `cortex.execution.module`
  importable only by `execution`, `main` and `cli`.
- **Server: the turn is detached.** `ExecutionModule.__init__` takes an optional `turn_buffer`
  (default: its own). `start_turn(...)` opens the buffer, spawns `_run_turn` as an
  `asyncio.Task` with a strong reference (the `_spawn_goal_task` pattern) and returns a
  `TurnStream` at once. `_run_turn` drains the unchanged `stream_chat` (trace capture still
  inside it), encodes each event with `encode_frame`, appends it to the buffer, calls the
  `on_done` callback on `ResponseDoneEvent` (the route's attribution enqueue), and completes the
  buffer on the terminal event, on `ErrorEvent` and in its `finally` path (an unexpected
  exception becomes an `error` frame with `code: null`). `resume_turn(session_id, turn_id, after)`
  validates synchronously with `TurnBuffer.replay` — so a missing turn is a 404 **before** any
  byte of stream — and returns `TurnStream(turn_id, buffer.follow(...))`, which replays
  `seq > after` and then yields live frames until the buffer completes.
- **Server: routes.** `chat_stream` resolves the session as today, then calls
  `execution_module.start_turn(...)` instead of iterating `stream_chat` inline, and streams
  `stream.frames` through `_sse_stream` → `_sse_frame` (`id: <seq>`, `event:`, `data:`;
  `_sse_event` is removed). `chat_stream_resume` (`GET /chat/stream/resume`, query `session_id`,
  `turn_id`, `after=0`) checks the session (existing 404 `not_found`), calls `resume_turn`, and
  maps `NoResumableTurn` to `404 {"error": "no_resumable_turn"}`. `stream_chat` itself is
  unchanged (other callers, and the trace seam tests, keep it).
- **App: a cache seam and a frame cursor.** `TurnEvent` gains `TurnOpenedEvent` (the `turn`
  frame); `CortexApi.streamChat` and the new `resumeTurn(sessionId, turnId, after)` return
  `Stream<TurnFrame>` where `TurnFrame` carries the decoded event and the `int? seq` parsed from
  the SSE `id:`. `HistoryCache` (new seam, like `PairingStore`) stores one versioned JSON entry
  under `cortex.cache.` for the current pairing: baseUrl, cachedAt, the last 20 sessions and the
  turns of up to 3 opened sessions (parts, status, reasoning, note, done, `serverTurnId`,
  `lastSeq`). No token and no header field exists in it. `ChatController` writes it debounced
  (250 ms) while streaming and on terminal states; `openSession` renders cached turns first with
  `stale: true` and `cachedAt`, then replaces them with server truth; `resumeTurn()` sets
  `TurnStatus.resuming`, replays from `lastSeq`, and on `no_resumable_turn` calls
  `_reconcileAfterNoResume` (`GET /sessions/{id}` replaces the open turns, the cut turn is marked
  incomplete, the cache is rewritten). `retryLast()` stays for `failed`/`incomplete`;
  `PairingController.unpair` also clears the cache; `SessionsController` returns a `SessionsView`
  (`sessions`, `stale`, `cachedAt`) seeded from the cache when the server cannot be reached.
- **Constants pinned here:** server `MAX_FRAMES = 2000`, `TURN_TTL = 10 min`; app
  `CortexCache.schemaVersion = 1`, `maxSessions = 3`, `writeDebounce = 250 ms`.

## Call stack

```diff
 POST /chat/stream
   authenticate (get_api_key)
   interaction_service.get_session / get_or_create_session
   _snapshot_rules(rule_service)
+  ExecutionModule.start_turn(session_id, user_message, max_iterations, stream, trace_enabled, on_done)
+    TurnBuffer.open(session_id, user_message)
+      -> turn_id; seq 1 = turn frame; supersedes the session's previous buffer
+    asyncio.create_task(_run_turn(turn_id, ...))            # strong ref in _turn_tasks
+      ExecutionModule.stream_chat(session_id, user_message, ...)   # unchanged seam, trace capture inside
+      encode_frame(event)                                   # LoopEvent -> (wire name, payload)
+      TurnBuffer.append(turn_id, event, data)
+      on_done(ResponseDoneEvent)                            # the route's enqueue_turn
+      TurnBuffer.complete(turn_id)
+    TurnStream(turn_id, buffer.follow(session_id, turn_id, 0))
+  _sse_stream(stream.frames)
+    _sse_frame(frame)                                       # id: <seq> + event + data
   StreamingResponse(text/event-stream)

 GET /chat/stream/resume?session_id=&turn_id=&after=
   authenticate (get_api_key)
   interaction_service.get_session(session_id)               # 404 not_found when unknown
+  ExecutionModule.resume_turn(session_id, turn_id, after)
+    TurnBuffer.replay(session_id, turn_id, after)          # raises NoResumableTurn -> 404
+    TurnBuffer.follow(session_id, turn_id, after)          # replay seq > after, then live
+  _sse_stream(stream.frames)
+    _sse_frame(frame)
   StreamingResponse(text/event-stream)
```

## File tree

```diff
 src/cortex/execution
+  ├── turns.py                     # NEW — WireFrame, TurnStream, NoResumableTurn, encode_frame, TurnBuffer, constants
~  ├── module.py                    # MODIFIED — optional TurnBuffer, start_turn, resume_turn, _run_turn
~  └── __init__.py                  # MODIFIED — publish TurnBuffer, TurnStream, WireFrame, NoResumableTurn
 src/cortex/api/routes
~  └── chat.py                      # MODIFIED — chat_stream via start_turn; chat_stream_resume; _sse_frame/_sse_stream; _sse_event removed
 pyproject.toml                     # MODIFIED — protected contract: execution internals private to execution
 mobile/lib/src/storage
+  └── history_cache.dart           # NEW — cached codec, HistoryCache seam, SharedPreferencesHistoryCache, CortexCache
 mobile/lib/src/api
~  ├── turn_event.dart              # MODIFIED — TurnOpenedEvent, 'turn' decode
~  └── cortex_api.dart              # MODIFIED — TurnFrame, streamChat returns Stream<TurnFrame>, resumeTurn
 mobile/lib/src/state
~  ├── chat_state.dart              # MODIFIED — TurnStatus.resuming, Turn.serverTurnId/lastSeq, ChatState.stale/cachedAt
~  ├── chat_controller.dart         # MODIFIED — cache-first open, resumeTurn, reconcile, seq tracking, debounced persist
~  └── providers.dart               # MODIFIED — historyCacheProvider, SessionsView, unpair clears cache
 mobile/lib/src/ui
~  ├── chat/chat_screen.dart        # MODIFIED — stale banner, resuming banner, Reconnect -> resumeTurn, interrupted note
~  ├── sessions_screen.dart         # MODIFIED — saved/offline banner, SessionsView
~  └── home_shell.dart              # MODIFIED — app resume attempts resumeTurn once
 mobile/lib/main.dart               # MODIFIED — builds SharedPreferencesHistoryCache at bootstrap
 tests/unit/execution/test_turn_buffer.py       # NEW — bounds, TTL, supersession, replay, follow, encode_frame
 tests/unit/api/test_chat_stream_resume.py      # NEW — route contract (ids, turn frame, disconnect, replay, 404, resume never restarts)
 tests/unit/api/test_chat_stream.py             # MODIFIED — fake execution module on the new interface; shipped wire assertions kept
 tests/unit/api/test_chat_attribution.py        # MODIFIED — fake execution module on the new interface; on_done attribution kept
 mobile/test/history_cache_test.dart            # NEW — codec, scoping, token-free, unpair clears, stale mark
 mobile/test/chat_turn_test.dart                # MODIFIED — resume instead of resend, resuming state, reconcile, stale banner
 mobile/test/api_client_test.dart               # MODIFIED — resumeTurn URL/query/auth, TurnFrame seq, turn decode
 mobile/test/sessions_goals_test.dart           # MODIFIED — SessionsView and cached list offline
 mobile/test/support/fakes.dart                 # MODIFIED — MemoryHistoryCache, FakeCortexApi.resumeTurn, TurnFrame streams
```

## Type signatures

### Server (Python, the machine part)

```json design
{
  "feature": "mobile-offline-resume",
  "call_stack": {
    "name": "POST /chat/stream",
    "children": [
      {
        "name": "authenticate (get_api_key)",
        "note": "unchanged",
        "children": []
      },
      {
        "name": "interaction_service.get_session / get_or_create_session",
        "note": "unchanged; session resolved before the turn",
        "children": []
      },
      {
        "name": "_snapshot_rules(rule_service)",
        "note": "unchanged; failure costs attribution, not the turn",
        "children": []
      },
      {
        "name": "~ ExecutionModule.start_turn(session_id, user_message, max_iterations, stream, trace_enabled, on_done)",
        "children": [
          {
            "name": "TurnBuffer.open(session_id, user_message)",
            "note": "new; returns turn_id, stores seq 1 turn frame, supersedes the session's previous buffer",
            "children": []
          },
          {
            "name": "asyncio.create_task(_run_turn(turn_id, ...))",
            "note": "new; strong ref in _turn_tasks",
            "children": [
              {
                "name": "ExecutionModule.stream_chat(session_id, user_message, max_iterations, stream, trace_enabled)",
                "note": "unchanged seam (trace capture inside)",
                "children": []
              },
              {
                "name": "encode_frame(event)",
                "note": "new; LoopEvent -> (wire name, payload), None for an unknown event",
                "children": []
              },
              {
                "name": "TurnBuffer.append(turn_id, event, data)",
                "note": "new; stores the frame, wakes followers",
                "children": []
              },
              {
                "name": "on_done(ResponseDoneEvent)",
                "note": "new callback: the route's enqueue_turn (unchanged attribution)",
                "children": []
              },
              {
                "name": "TurnBuffer.complete(turn_id)",
                "note": "new; terminal frame stored and followers woken",
                "children": []
              }
            ]
          },
          {
            "name": "TurnStream(turn_id, buffer.follow(session_id, turn_id, 0))",
            "note": "new; returned immediately",
            "children": []
          }
        ]
      },
      {
        "name": "+ _sse_stream(stream.frames)",
        "children": [
          {
            "name": "+ _sse_frame(frame)",
            "note": "id: <seq> + event + data",
            "children": []
          }
        ]
      },
      {
        "name": "StreamingResponse(text/event-stream)",
        "note": "unchanged headers",
        "children": []
      }
    ]
  },
  "file_tree": [
    {
      "kind": "add",
      "path": "src/cortex/execution/turns.py",
      "note": "NEW — WireFrame, TurnStream, NoResumableTurn, encode_frame, TurnBuffer, MAX_FRAMES/TURN_TTL"
    },
    {
      "kind": "mod",
      "path": "src/cortex/execution/module.py",
      "note": "MODIFIED — optional TurnBuffer in __init__; start_turn, resume_turn, _run_turn; stream_chat unchanged"
    },
    {
      "kind": "mod",
      "path": "src/cortex/execution/__init__.py",
      "note": "MODIFIED — publish TurnBuffer, TurnStream, WireFrame, NoResumableTurn through the door"
    },
    {
      "kind": "mod",
      "path": "src/cortex/api/routes/chat.py",
      "note": "MODIFIED — chat_stream delegates to start_turn; new chat_stream_resume; _sse_frame/_sse_stream; _sse_event removed"
    },
    {
      "kind": "mod",
      "path": "pyproject.toml",
      "note": "MODIFIED — protected contract: cortex.execution.turns and cortex.execution.module private to execution, main, cli"
    },
    {
      "kind": "add",
      "path": "mobile/lib/src/storage/history_cache.dart",
      "note": "NEW — CachedTurn/CachedHistory codec, HistoryCache seam, SharedPreferencesHistoryCache, CortexCache constants"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/api/turn_event.dart",
      "note": "MODIFIED — TurnOpenedEvent and the 'turn' decode"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/api/cortex_api.dart",
      "note": "MODIFIED — TurnFrame; streamChat returns Stream<TurnFrame>; resumeTurn on GET /chat/stream/resume"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/state/chat_state.dart",
      "note": "MODIFIED — TurnStatus.resuming; Turn.serverTurnId/lastSeq; ChatState.stale/cachedAt"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/state/chat_controller.dart",
      "note": "MODIFIED — cache-first openSession, resumeTurn, no_resumable_turn reconcile, seq tracking, debounced persist"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/state/providers.dart",
      "note": "MODIFIED — historyCacheProvider, SessionsView + cache-backed SessionsController, unpair clears cache"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/ui/chat/chat_screen.dart",
      "note": "MODIFIED — stale banner, resuming banner, Reconnect -> resumeTurn, interrupted note"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/ui/sessions_screen.dart",
      "note": "MODIFIED — saved/offline banner, reads SessionsView"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/src/ui/home_shell.dart",
      "note": "MODIFIED — app resume attempts resumeTurn once for an unfinished last turn"
    },
    {
      "kind": "mod",
      "path": "mobile/lib/main.dart",
      "note": "MODIFIED — SharedPreferencesHistoryCache built at bootstrap and overrides historyCacheProvider"
    },
    {
      "kind": "add",
      "path": "tests/unit/execution/test_turn_buffer.py",
      "note": "NEW — bounds, TTL, supersession, replay, follow, encode_frame"
    },
    {
      "kind": "add",
      "path": "tests/unit/api/test_chat_stream_resume.py",
      "note": "NEW — route contract: ids/turn frame, disconnect keeps the turn, replay after cursor, 404 no_resumable_turn, resume never restarts"
    },
    {
      "kind": "mod",
      "path": "tests/unit/api/test_chat_stream.py",
      "note": "MODIFIED — fake execution module implements start_turn/resume_turn; shipped wire assertions kept"
    },
    {
      "kind": "mod",
      "path": "tests/unit/api/test_chat_attribution.py",
      "note": "MODIFIED — fake execution module implements start_turn/resume_turn; on_done attribution assertions kept"
    },
    {
      "kind": "add",
      "path": "mobile/test/history_cache_test.dart",
      "note": "NEW — codec, baseUrl/version scoping, token-free, unpair clears, stale mark"
    },
    {
      "kind": "mod",
      "path": "mobile/test/chat_turn_test.dart",
      "note": "MODIFIED — disconnect -> resume (never resend), resuming state, no_resumable_turn reconcile, stale banner"
    },
    {
      "kind": "mod",
      "path": "mobile/test/api_client_test.dart",
      "note": "MODIFIED — resumeTurn URL/query/auth, TurnFrame seq from id, turn frame decode"
    },
    {
      "kind": "mod",
      "path": "mobile/test/sessions_goals_test.dart",
      "note": "MODIFIED — SessionsView and the cached list offline"
    },
    {
      "kind": "mod",
      "path": "mobile/test/support/fakes.dart",
      "note": "MODIFIED — MemoryHistoryCache, FakeCortexApi.resumeTurn and TurnFrame streams"
    }
  ],
  "signatures": [
    {
      "module": "src/cortex/execution/turns.py",
      "language": "python",
      "code": "MAX_FRAMES = 2000\nTURN_TTL = timedelta(minutes=10)\n\n@dataclass(frozen=True)\nclass WireFrame:\n    seq: int\n    event: str\n    data: dict[str, Any]\n\n@dataclass(frozen=True)\nclass TurnStream:\n    turn_id: str\n    frames: AsyncIterator[WireFrame]\n\nclass NoResumableTurn(Exception):\n    ...\n\ndef encode_frame(event: LoopEvent) -> tuple[str, dict[str, Any]] | None:\n    ...\n\nclass TurnBuffer:\n    def __init__(self, *, max_frames: int = MAX_FRAMES, ttl: timedelta = TURN_TTL, clock: Callable[[], datetime] = _utcnow) -> None:\n        ...\n    def open(self, session_id: UUID, user_message: str) -> str:\n        ...\n    def append(self, turn_id: str, event: str, data: dict[str, Any]) -> WireFrame | None:\n        ...\n    def complete(self, turn_id: str) -> None:\n        ...\n    def replay(self, session_id: UUID, turn_id: str, after: int) -> list[WireFrame]:\n        ...\n    async def follow(self, session_id: UUID, turn_id: str, after: int) -> AsyncIterator[WireFrame]:\n        ...\n"
    },
    {
      "module": "src/cortex/execution/module.py",
      "language": "python",
      "code": "class ExecutionModule:\n    def __init__(self, agent_loop: AgentLoop, goal_repository: GoalRepository, event_bus: EventBus | None = None, trace_recorder: TraceRecorder | None = None, conversation_extractor: ConversationFactExtractor | None = None, turn_buffer: TurnBuffer | None = None) -> None:\n        ...\n\n    async def stream_chat(self, session_id: UUID, user_message: str, *, max_iterations: int | None = None, stream: bool = False, trace_enabled: bool = False) -> AsyncGenerator[LoopEvent, None]:\n        ...\n\n    def start_turn(self, *, session_id: UUID, user_message: str, max_iterations: int | None = None, stream: bool = True, trace_enabled: bool = False, on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None) -> TurnStream:\n        ...\n\n    def resume_turn(self, session_id: UUID, turn_id: str, after: int) -> TurnStream:\n        ...\n\n    async def _run_turn(self, turn_id: str, *, session_id: UUID, user_message: str, max_iterations: int | None = None, stream: bool = True, trace_enabled: bool = False, on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None) -> None:\n        ...\n"
    },
    {
      "module": "src/cortex/api/routes/chat.py",
      "language": "python",
      "code": "async def chat_stream(request: ChatRequest, key: str = Depends(get_api_key), interaction_service: InteractionService = Depends(get_interaction_service), execution_module: ExecutionModule = Depends(get_execution_module), rule_service: RuleService = Depends(get_rule_service), feedback_queue: FeedbackQueue = Depends(get_feedback_queue)) -> StreamingResponse:\n    ...\n\nasync def chat_stream_resume(session_id: UUID, turn_id: str, after: int = 0, key: str = Depends(get_api_key), interaction_service: InteractionService = Depends(get_interaction_service), execution_module: ExecutionModule = Depends(get_execution_module)) -> StreamingResponse:\n    ...\n\ndef _sse_frame(frame: WireFrame) -> str:\n    ...\n\nasync def _sse_stream(frames: AsyncIterator[WireFrame]) -> AsyncIterator[str]:\n    ...\n"
    }
  ],
  "data_flow": {
    "nodes": [
      {
        "id": "chat_stream",
        "kind": "mod",
        "module": "src/cortex/api/routes/chat.py"
      },
      {
        "id": "chat_stream_resume",
        "kind": "add",
        "module": "src/cortex/api/routes/chat.py"
      },
      {
        "id": "_sse_stream",
        "kind": "add",
        "module": "src/cortex/api/routes/chat.py"
      },
      {
        "id": "_sse_frame",
        "kind": "add",
        "module": "src/cortex/api/routes/chat.py"
      },
      {
        "id": "ExecutionModule.start_turn",
        "kind": "add",
        "module": "src/cortex/execution/module.py"
      },
      {
        "id": "ExecutionModule.resume_turn",
        "kind": "add",
        "module": "src/cortex/execution/module.py"
      },
      {
        "id": "ExecutionModule._run_turn",
        "kind": "add",
        "module": "src/cortex/execution/module.py"
      },
      {
        "id": "ExecutionModule.stream_chat",
        "kind": "keep",
        "module": "src/cortex/execution/module.py"
      },
      {
        "id": "encode_frame",
        "kind": "add",
        "module": "src/cortex/execution/turns.py"
      },
      {
        "id": "TurnBuffer.open",
        "kind": "add",
        "module": "src/cortex/execution/turns.py"
      },
      {
        "id": "TurnBuffer.append",
        "kind": "add",
        "module": "src/cortex/execution/turns.py"
      },
      {
        "id": "TurnBuffer.complete",
        "kind": "add",
        "module": "src/cortex/execution/turns.py"
      },
      {
        "id": "TurnBuffer.replay",
        "kind": "add",
        "module": "src/cortex/execution/turns.py"
      },
      {
        "id": "TurnBuffer.follow",
        "kind": "add",
        "module": "src/cortex/execution/turns.py"
      }
    ],
    "edges": [
      {
        "from": "chat_stream",
        "to": "ExecutionModule.start_turn"
      },
      {
        "from": "chat_stream",
        "to": "_sse_stream"
      },
      {
        "from": "chat_stream_resume",
        "to": "ExecutionModule.resume_turn"
      },
      {
        "from": "chat_stream_resume",
        "to": "_sse_stream"
      },
      {
        "from": "_sse_stream",
        "to": "_sse_frame"
      },
      {
        "from": "ExecutionModule.start_turn",
        "to": "TurnBuffer.open"
      },
      {
        "from": "ExecutionModule.start_turn",
        "to": "ExecutionModule._run_turn"
      },
      {
        "from": "ExecutionModule.resume_turn",
        "to": "TurnBuffer.replay"
      },
      {
        "from": "ExecutionModule.resume_turn",
        "to": "TurnBuffer.follow"
      },
      {
        "from": "ExecutionModule._run_turn",
        "to": "ExecutionModule.stream_chat"
      },
      {
        "from": "ExecutionModule._run_turn",
        "to": "encode_frame"
      },
      {
        "from": "ExecutionModule._run_turn",
        "to": "TurnBuffer.append"
      },
      {
        "from": "ExecutionModule._run_turn",
        "to": "TurnBuffer.complete"
      },
      {
        "from": "TurnBuffer.follow",
        "to": "TurnBuffer.replay"
      }
    ]
  },
  "contracts": [
    {
      "site": "chat_stream",
      "callee": "ExecutionModule.start_turn",
      "exits": [
        {
          "kind": "returns",
          "type": "TurnStream(turn_id, frames) — never None",
          "handled_at": "src/cortex/api/routes/chat.py: chat_stream passes stream.frames to _sse_stream inside StreamingResponse"
        },
        {
          "kind": "absent",
          "type": "never absent — the session was resolved above, so session_id is a UUID before start_turn is called",
          "handled_at": "src/cortex/api/routes/chat.py: chat_stream resolves the session before calling start_turn (404 not_found when unknown)"
        },
        {
          "kind": "raises",
          "type": "NoResumableTurn cannot come from start_turn; an unexpected top-level failure escapes before the response starts and the app answers 500",
          "handled_at": "src/cortex/api/main.py: the app exception handler answers 500 before any stream is started; errors inside the turn task become an error frame"
        },
        {
          "kind": "effect",
          "type": "starts the detached turn and the buffer; the loop persists the user message and each completed iteration as today",
          "handled_at": null
        }
      ]
    },
    {
      "site": "chat_stream",
      "callee": "_sse_stream",
      "exits": [
        {
          "kind": "returns",
          "type": "async iterator of SSE frame texts for the turn",
          "handled_at": "src/cortex/api/routes/chat.py: returned to StreamingResponse with the shipped text/event-stream headers"
        },
        {
          "kind": "absent",
          "type": "never empty — seq 1 (the turn frame) is already in the buffer when start_turn returns",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.open appends seq 1 before start_turn builds the TurnStream"
        },
        {
          "kind": "raises",
          "type": "asyncio.CancelledError on client disconnect cancels this reader only, never the turn task",
          "handled_at": "src/cortex/execution/module.py: the task reference is held in ExecutionModule._turn_tasks, not in the response generator"
        },
        {
          "kind": "effect",
          "type": "reads the buffer; writes no history and calls no tool",
          "handled_at": null
        }
      ]
    },
    {
      "site": "chat_stream_resume",
      "callee": "ExecutionModule.resume_turn",
      "exits": [
        {
          "kind": "returns",
          "type": "TurnStream(turn_id, frames) for the matching buffered turn",
          "handled_at": "src/cortex/api/routes/chat.py: chat_stream_resume hands stream.frames to _sse_stream"
        },
        {
          "kind": "absent",
          "type": "never None — a missing buffer raises NoResumableTurn instead of returning",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.replay raises NoResumableTurn for absent/expired/superseded/mismatched/past-end"
        },
        {
          "kind": "raises",
          "type": "NoResumableTurn -> HTTP 404 {\"error\": \"no_resumable_turn\"} before the stream starts",
          "handled_at": "src/cortex/api/routes/chat.py: chat_stream_resume catches NoResumableTurn and raises HTTPException(404) before StreamingResponse"
        },
        {
          "kind": "effect",
          "type": "none — read-only on the buffer",
          "handled_at": null
        }
      ]
    },
    {
      "site": "chat_stream_resume",
      "callee": "_sse_stream",
      "exits": [
        {
          "kind": "returns",
          "type": "async iterator of the replayed frames (seq > after) and then the live tail",
          "handled_at": "src/cortex/api/routes/chat.py: returned to StreamingResponse with the shipped headers"
        },
        {
          "kind": "absent",
          "type": "never empty — replay validated at least one frame exists at seq > after",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.replay raises when after is at or past the last buffered seq"
        },
        {
          "kind": "raises",
          "type": "CancelledError on disconnect stops this reader; the turn keeps running in its task",
          "handled_at": "src/cortex/execution/module.py: the turn task is owned by _turn_tasks"
        },
        {
          "kind": "effect",
          "type": "reads the buffer; writes no history and calls no tool",
          "handled_at": null
        }
      ]
    },
    {
      "site": "_sse_stream",
      "callee": "_sse_frame",
      "exits": [
        {
          "kind": "returns",
          "type": "str: `id: <seq>\\nevent: <event>\\ndata: <json>\\n\\n`",
          "handled_at": "src/cortex/api/routes/chat.py: _sse_stream yields it to StreamingResponse"
        },
        {
          "kind": "absent",
          "type": "never None — _sse_frame returns str for every WireFrame",
          "handled_at": "src/cortex/api/routes/chat.py: _sse_frame formats the three lines unconditionally"
        },
        {
          "kind": "raises",
          "type": "json.dumps over the shipped payload types (str/int/bool/list/dict/None) cannot fail; if it ever did, the generator error ends the response",
          "handled_at": "src/cortex/api/routes/chat.py: error ends the response stream; the client marks the turn incomplete and reconciles from GET /sessions/{id}"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule.start_turn",
      "callee": "TurnBuffer.open",
      "exits": [
        {
          "kind": "returns",
          "type": "turn_id (uuid4 str); frame seq 1 (event turn, {turn_id, session_id}) is stored and the session's previous buffer is superseded",
          "handled_at": "src/cortex/execution/module.py: start_turn wraps it in TurnStream(turn_id=..., frames=buffer.follow(...))"
        },
        {
          "kind": "absent",
          "type": "never None — open always returns the new turn_id",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.open creates the turn record before returning"
        },
        {
          "kind": "raises",
          "type": "MemoryError only (the buffer is process memory); anything else propagates to the route before the response starts (500)",
          "handled_at": "src/cortex/api/main.py: the app exception handler answers 500 before any stream is started"
        },
        {
          "kind": "effect",
          "type": "supersedes the session's previous buffer; the superseded turn's attached readers keep receiving their frames",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule.start_turn",
      "callee": "ExecutionModule._run_turn",
      "exits": [
        {
          "kind": "returns",
          "type": "None when the detached turn finishes",
          "handled_at": "src/cortex/execution/module.py: the task's done callback discards the strong reference from _turn_tasks"
        },
        {
          "kind": "absent",
          "type": "not applicable — asyncio.create_task either returns a task or raises",
          "handled_at": "src/cortex/execution/module.py: start_turn adds the task to _turn_tasks before returning the TurnStream"
        },
        {
          "kind": "raises",
          "type": "every exception inside _run_turn is caught there and turned into an error frame (or completes an already-terminal buffer)",
          "handled_at": "src/cortex/execution/module.py: _run_turn try/except appends the error frame {error, code: null} and completes the buffer"
        },
        {
          "kind": "effect",
          "type": "spawns the turn: the loop, its history writes and on_done run in the task, not in the request",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule.resume_turn",
      "callee": "TurnBuffer.replay",
      "exits": [
        {
          "kind": "returns",
          "type": "list of buffered WireFrames with seq > after (possibly empty when the reader is caught up with a running turn)",
          "handled_at": "src/cortex/execution/module.py: resume_turn validates with replay, then returns TurnStream(turn_id, buffer.follow(session_id, turn_id, after))"
        },
        {
          "kind": "absent",
          "type": "no buffer, expired, superseded, turn_id mismatch, or after at/past the last buffered frame -> NoResumableTurn",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.replay raises NoResumableTurn in all five cases"
        },
        {
          "kind": "raises",
          "type": "NoResumableTurn — the only ordinary exception; it propagates to the route's 404",
          "handled_at": "src/cortex/api/routes/chat.py: chat_stream_resume maps NoResumableTurn to HTTP 404 no_resumable_turn"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule.resume_turn",
      "callee": "TurnBuffer.follow",
      "exits": [
        {
          "kind": "returns",
          "type": "TurnStream(turn_id, fresh async iterator from after: replay then live tail until the buffer is complete)",
          "handled_at": "src/cortex/api/routes/chat.py: chat_stream_resume streams stream.frames"
        },
        {
          "kind": "absent",
          "type": "never None — follow is called only after replay validated the turn",
          "handled_at": "src/cortex/execution/module.py: resume_turn calls replay before follow"
        },
        {
          "kind": "raises",
          "type": "None of its own at call time; the generator raises NoResumableTurn only if the turn is superseded between call and first frame",
          "handled_at": "src/cortex/api/routes/chat.py: the stream ends without done; the client marks the turn incomplete and reconciles from GET /sessions/{id}"
        },
        {
          "kind": "effect",
          "type": "registers a subscriber on the turn; unregisters on generator close",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule._run_turn",
      "callee": "ExecutionModule.stream_chat",
      "exits": [
        {
          "kind": "returns",
          "type": "AsyncGenerator of LoopEvents (the shipped stream; trace capture inside when trace_enabled and the recorder was injected)",
          "handled_at": "src/cortex/execution/module.py: the async for loop in _run_turn drains it"
        },
        {
          "kind": "absent",
          "type": "a turn that produces no event still ends: the loop either yields an event or raises",
          "handled_at": "src/cortex/execution/module.py: _run_turn completes the buffer when the stream ends without a terminal frame"
        },
        {
          "kind": "raises",
          "type": "an exception raised by the stream (e.g. MaxIterationsError after the error event) is caught in _run_turn",
          "handled_at": "src/cortex/execution/module.py: _run_turn appends an error frame when the buffer is not complete, then completes it"
        },
        {
          "kind": "effect",
          "type": "reads and persists the session history and may execute tools",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule._run_turn",
      "callee": "encode_frame",
      "exits": [
        {
          "kind": "returns",
          "type": "(event_name, data) with the shipped wire name and payload fields",
          "handled_at": "src/cortex/execution/module.py: _run_turn passes the tuple to TurnBuffer.append"
        },
        {
          "kind": "absent",
          "type": "None for an unknown LoopEvent subclass — logged and skipped, never written on the wire",
          "handled_at": "src/cortex/execution/module.py: _run_turn logs a warning and continues when encode_frame returns None"
        },
        {
          "kind": "raises",
          "type": "no ordinary exception — a pure attribute-to-dict mapping over typed LoopEvents",
          "handled_at": "src/cortex/execution/turns.py: encode_frame builds the payload dict only; it performs no I/O and calls no other function"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule._run_turn",
      "callee": "TurnBuffer.append",
      "exits": [
        {
          "kind": "returns",
          "type": "WireFrame(seq, event, data) when stored",
          "handled_at": "src/cortex/execution/module.py: _run_turn keeps draining the loop frame by frame"
        },
        {
          "kind": "absent",
          "type": "None when the buffer is capped, expired or superseded",
          "handled_at": "src/cortex/execution/module.py: _run_turn ignores None and keeps draining; the attached readers still receive live frames"
        },
        {
          "kind": "raises",
          "type": "MemoryError only — the buffer is in memory",
          "handled_at": "src/cortex/execution/module.py: _run_turn's try/except answers it with an error frame and completes the buffer"
        },
        {
          "kind": "effect",
          "type": "stores the frame and wakes every waiting follower",
          "handled_at": null
        }
      ]
    },
    {
      "site": "ExecutionModule._run_turn",
      "callee": "TurnBuffer.complete",
      "exits": [
        {
          "kind": "returns",
          "type": "None",
          "handled_at": "src/cortex/execution/module.py: called on ResponseDoneEvent (after on_done), on ErrorEvent and in the finally path"
        },
        {
          "kind": "absent",
          "type": "idempotent — completing an already-complete buffer is a no-op",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.complete returns early when the turn is already complete or unknown"
        },
        {
          "kind": "raises",
          "type": "no ordinary exception — flips the state and notifies waiters",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.complete sets terminal_at and wakes the turn's followers"
        },
        {
          "kind": "effect",
          "type": "marks terminal_at and wakes every follower so their streams end",
          "handled_at": null
        }
      ]
    },
    {
      "site": "TurnBuffer.follow",
      "callee": "TurnBuffer.replay",
      "exits": [
        {
          "kind": "returns",
          "type": "the replayed suffix from after, yielded before any live frame",
          "handled_at": "src/cortex/execution/turns.py: TurnBuffer.follow yields the replayed frames first, then reads live ones"
        },
        {
          "kind": "absent",
          "type": "NoResumableTurn if the turn is superseded between resume_turn's validation and the first frame",
          "handled_at": "src/cortex/execution/module.py: the request's stream ends without a terminal frame; the client marks the turn incomplete and reconciles"
        },
        {
          "kind": "raises",
          "type": "NoResumableTurn — the same exception, produced inside the stream generator",
          "handled_at": "src/cortex/api/routes/chat.py: the response generator ends; the client's onDone sees no done frame and reconciles"
        },
        {
          "kind": "effect",
          "type": "none",
          "handled_at": null
        }
      ]
    }
  ]
}
```

### Client (Dart)

```dart
// mobile/lib/src/api/turn_event.dart
final class TurnOpenedEvent extends TurnEvent {
  const TurnOpenedEvent({required this.turnId, required this.sessionId});
  final String turnId;
  final String sessionId;
}
TurnEvent? decodeTurnEvent(SseFrame frame); // 'turn' -> TurnOpenedEvent; unknown stays null

// mobile/lib/src/api/cortex_api.dart
class TurnFrame {
  const TurnFrame({required this.event, this.seq});
  final TurnEvent event;
  final int? seq;                 // from the SSE `id:` line
}
abstract interface class CortexApi {
  Stream<TurnFrame> streamChat({required String sessionId, required String message}); // modified return
  Stream<TurnFrame> resumeTurn({required String sessionId, required String turnId, required int after}); // new
}

// mobile/lib/src/storage/history_cache.dart
class CachedTurn { /* turnId, serverTurnId, lastSeq, userMessage, status, reasoning, note, done, parts */ }
class CachedHistory {
  final int version;
  final String baseUrl;
  final DateTime cachedAt;
  final List<Session> sessions;
  final Map<String, List<CachedTurn>> turns;
  Map<String, Object?> toJson();
  static CachedHistory? fromJson(Map<String, Object?> json, {required String baseUrl}); // null on version/shape/baseUrl mismatch
}
abstract interface class HistoryCache {
  Future<CachedHistory?> load();
  Future<void> save(CachedHistory history);
  Future<void> clear();
}
class SharedPreferencesHistoryCache implements HistoryCache { /* owns the `cortex.cache.` keys */ }
abstract final class CortexCache {
  static const int schemaVersion = 1;
  static const String keyPrefix = 'cortex.cache.';
  static const int maxSessions = 3;
  static const Duration writeDebounce = Duration(milliseconds: 250);
}

// mobile/lib/src/state/chat_state.dart
enum TurnStatus { streaming, awaitingAnswer, complete, incomplete, failed, disconnected, resuming }
// Turn gains: serverTurnId (String?), lastSeq (int, default 0)
// ChatState gains: stale (bool, default false), cachedAt (DateTime?)

// mobile/lib/src/state/providers.dart
class SessionsView {
  const SessionsView({required this.sessions, this.stale = false, this.cachedAt});
  final List<Session> sessions;
  final bool stale;
  final DateTime? cachedAt;
}
final Provider<HistoryCache> historyCacheProvider; // overridden at bootstrap and in tests

// mobile/lib/src/state/chat_controller.dart
Future<void> resumeTurn();                      // resuming -> replay -> complete / awaitingAnswer / incomplete
// openSession: cached turns first (stale), then server truth; _reconcileAfterNoResume: GET /sessions/{id}
```

## Premises

- **Premise**: the loop persists the user message at turn start, so a resend duplicates the
  session's history.
  - verdict: confirmed
  - evidence: docs/specs/mobile-offline-resume.md § Premises row 12 (measured `src/cortex/agentic/loop.py:218`).
- **Premise**: `ExecutionModule.stream_chat` is the single loop-driving seam the chat route uses
  and remains the trace boundary; the resume path can stay clear of `trace`.
  - verdict: confirmed
  - evidence: src/cortex/api/routes/chat.py:170-176 calls `execution_module.stream_chat`; src/cortex/execution/module.py:159-163 gates `recorder.capture` on `trace_enabled and recorder is not None`.
- **Premise**: existing SSE frames carry no `id:` line, and the app's parser already reads an
  `id:` and ignores unknown event names.
  - verdict: confirmed
  - evidence: docs/specs/mobile-offline-resume.md § Premises rows 7–8 (measured `src/cortex/api/routes/chat.py:274` and `mobile/lib/src/api/sse.dart:126`).
- **Premise**: a route-level test can drive the resume contract with a fake execution module
  (no socket, no database), as the shipped chat stream tests do.
  - verdict: confirmed
  - evidence: tests/unit/api/test_chat_stream.py:61 and tests/unit/api/fakes.py:build_client.
- **Premise**: `shared_preferences` is already wired at bootstrap and needs no codegen; the
  cache payload is small text.
  - verdict: confirmed
  - evidence: mobile/lib/main.dart:28, mobile/pubspec.yaml:39 (measured in the spec's phase 1).
- **Premise**: one uvicorn process serves the API, so an in-memory buffer is visible to the
  reconnecting request.
  - verdict: confirmed
  - evidence: docs/specs/mobile-offline-resume.md § Premises row 11 (measured `grep -c workers` = 0 in `src/cortex/__main__.py`, `Dockerfile`, `docker-compose.yml`).
- **Premise**: a turn's buffer fits comfortably in process memory at `MAX_FRAMES = 2000`
  (frames are small typed payloads; one buffer per session, lazily expired at 10 minutes).
  - verdict: confirmed
  - evidence: the largest payload per frame is `tool_done`/`done` text; one turn per session and a 2000-frame cap bound the map, and `tests/unit/execution/test_turn_buffer.py` pins the cap. No live server measurement was possible here — the bound is a design budget, revisit if a real turn ever approaches it.

## External fixtures

No external fixtures: every test double is an in-repo seam (a fake execution module implementing
the published interface; an in-memory `HistoryCache` and a fake `CortexApi`), not a sample of a
system the repository does not own. No fixtures manifest is needed.

## Decision — server turn buffer and resume wire contract

- **Choice**: a process-local per-session turn buffer with a detached turn task, `id: <seq>` on
  every SSE frame plus an opening `turn` frame carrying `turn_id`, and
  `GET /chat/stream/resume?session_id=&turn_id=&after=` replaying `seq > after` and then the live
  tail, answering `404 no_resumable_turn` before the stream when the turn is not resumable.
  `loop_events` stays the opt-in pseudonymized trace store and is not touched.
- **Alternatives rejected**: using `loop_events` as the resume log — opt-in, pseudonymized through
  the PII sidecar and retention-deleted, so it cannot carry the text the user saw; client-side
  replay only — a cut turn is not persisted server-side, so nothing can be resumed; a Postgres
  `turn_events` table — a migration and a hot-path write for a minutes-long window on a single
  process; reusing `POST /sessions/{id}/resume` — that route mutates the session lifecycle.
- **Consequences**: the API gains one route and two wire additions; an older app ignores both and
  keeps today's behaviour; a server restart loses live buffers and the app reconciles from
  `GET /sessions/{id}` instead of inventing; `docs/specs/mobile-app.md` must be updated where it
  says there is no cache and no resume endpoint.
- **Owner sign-off**: 2026-12-28, owner in chat — "Cache + resume server (Recommended)" (recorded
  verbatim in `docs/specs/mobile-offline-resume.md` § Design answers; ADR-0034).

## Decision — the history cache runs on shared_preferences, scoped to the pairing

- **Choice**: the app's cache is one versioned JSON entry under `cortex.cache.` in
  `shared_preferences`, keyed by the pairing's `baseUrl`, holding the last 20 sessions and the
  turns of up to 3 opened sessions, written debounced (250 ms) and cleared by unpair; no token
  and no header field is ever serialized; a placeholder (what is not the current pairing or not
  the current schema) is ignored and overwritten.
- **Alternatives rejected**: sqlite/drift — a codegen plugin and build step for a read model of
  small text, against the app's no-codegen rule and `L-009`/`L-010`; keeping the cache in memory
  only — it would not survive the app being closed in a dead zone; storing the token alongside
  the cache — it would put a credential in the preferences store instead of the keystore.
- **Consequences**: the cache is best-effort and small, bounded to 3 opened sessions; unpair is
  the only action that clears it; a `401` surfaces as a pairing problem and does not wipe saved
  history; the server's database remains the truth.
- **Owner sign-off**: 2026-12-28, owner in chat — "Cache + resume server (Recommended)" — the
  local cache of sessions and the open turn was the owner's chosen approach; the storage engine
  is the design's choice inside it (`L-007`), recorded in the spec's Implementation Decisions.

## Decision — the turn buffer and the frame encoder live in cortex.execution

- **Choice**: `TurnBuffer`, `WireFrame`, `TurnStream`, `NoResumableTurn` and `encode_frame` live in
  `src/cortex/execution/turns.py`, published through `cortex.execution.__init__`;
  `cortex.api.routes.chat` only formats frames to SSE text and maps `NoResumableTurn` to 404.
  `pyproject.toml` gains the protected contract `execution internals are private to execution`
  (`cortex.execution.turns`, `cortex.execution.module`, allowed importers `cortex.execution`,
  `cortex.main`, `cortex.cli`).
- **Alternatives rejected**: keeping the buffer and the detached task in the `api` route — the
  turn's lifetime would depend on the route layer, which owns no server state, and the retry
  would have to reach into it; encoding frames in `api` and having `execution` call it — an
  upward import, forbidden by the layer contract (`cortex.api` sits above `cortex.execution`);
  a second `stream_events` module — a new module for five types that belong to the loop's owner.
- **Consequences**: one module owns the turn's life and its replayable frames; the frame-name
  mapping moves out of the route (same names and payloads, `test_chat_stream.py` pins them); the
  new contract is proven red by a control violation in phase 6 before it is kept.
- **Owner sign-off**: 2026-12-28, owner in chat — "Cache + resume server (Recommended)" — the
  server contract was the owner's chosen direction; the module placement is the design's choice
  inside it (`L-007`), recorded in the spec's System Architecture.

## What the implementer must show

- The four exits of every contract in `contracts` above: a test for each dispatchable exit
  (returns, absent, raises) and an assertion for each effect, at the seams those entries name.
- The 17 rows of the spec's `### System invariants`, tests first (red), then the code — the
  `Verified in` column names the files and functions this design shapes.
- `uv run python -m pytest tests/unit/execution/test_turn_buffer.py
  tests/unit/api/test_chat_stream_resume.py tests/unit/api/test_chat_stream.py
  tests/unit/api/test_chat_attribution.py`, `cd mobile && flutter analyze && flutter test`, and
  `uv run lint-imports` after adding the `protected` contract (with its control violation proven
  red first).
