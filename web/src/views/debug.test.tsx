import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  NotFoundError,
  UnauthorizedError,
  type CortexClient,
} from "../api/client";
import type {
  DebugEvent,
  DebugEventPage,
  DebugRun,
  DebugThreadDetail,
  DebugThreadPage,
  DebugThreadSummary,
} from "../api/types";
import { parseRoute } from "../lib/routes";
import {
  DebugPanel,
  DebugRunDetail,
  DebugThreadDetail as ThreadDetailView,
  DebugThreadsList,
  EVENT_TYPES,
} from "./DebugPanel";

function thread(overrides: Partial<DebugThreadSummary> = {}): DebugThreadSummary {
  return {
    id: "thread-main-1",
    conversation_id: "conv-1",
    kind: "main",
    state: "active",
    title: "Main thread",
    summary: "Summary of the main thread",
    message_count: 2,
    run_count: 1,
    last_activity_at: "2026-12-29T10:00:00Z",
    created_at: "2026-12-29T09:00:00Z",
    ...overrides,
  };
}

function run(overrides: Partial<DebugRun> = {}): DebugRun {
  return {
    id: "run-1",
    conversation_id: "conv-1",
    thread_id: "thread-main-1",
    kind: "chat",
    status: "completed",
    stop_reason: "responded",
    goal_id: null,
    started_at: "2026-12-29T10:00:00Z",
    ended_at: "2026-12-29T10:00:01Z",
    latency_ms: 1234,
    prompt_tokens: 10,
    completion_tokens: 20,
    total_tokens: 30,
    error: null,
    metadata: {},
    ...overrides,
  };
}

function event(
  seq: number,
  type: string,
  payload: Record<string, unknown> = {},
): DebugEvent {
  return {
    id: seq,
    run_id: "run-1",
    conversation_id: "conv-1",
    thread_id: "thread-main-1",
    seq,
    event_type: type,
    payload,
    created_at: `2026-12-29T10:00:${String(seq).padStart(2, "0")}Z`,
  };
}

function fakeClient(overrides: Partial<CortexClient> = {}): CortexClient {
  return {
    getConversation: vi.fn(async () => {
      throw new Error("unused");
    }),
    getPendingConsent: vi.fn(async () => null),
    streamChat: vi.fn(async () => undefined),
    resumeStream: vi.fn(async () => undefined),
    listThreads: vi.fn(async (): Promise<DebugThreadPage> => ({
      items: [],
      next_before: null,
    })),
    getThread: vi.fn(async () => {
      throw new Error("unused");
    }),
    getRun: vi.fn(async () => run()),
    listRunEvents: vi.fn(async (): Promise<DebugEventPage> => ({
      events: [],
      next_after_seq: null,
    })),
    ...overrides,
  };
}

function flushMicrotasks(rounds = 6): Promise<void> {
  return (async () => {
    for (let index = 0; index < rounds; index += 1) {
      await Promise.resolve();
    }
  })();
}

function setVisibility(state: DocumentVisibilityState): void {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

afterEach(() => {
  vi.useRealTimers();
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => "visible",
  });
});

describe("debug panel", () => {
  it("threads list filters and pages", async () => {
    const calls: unknown[] = [];
    const main = thread();
    const older = thread({
      id: "thread-old",
      title: "Older legacy thread",
      summary: "Legacy summary",
      kind: "legacy",
      state: "ended",
      message_count: 7,
      run_count: 3,
      last_activity_at: "2026-12-20T08:15:00Z",
    });
    const goal = thread({
      id: "thread-goal",
      title: "Audit billing",
      summary: "Goal summary",
      kind: "goal",
      state: "idle",
    });
    let deferred: ((page: DebugThreadPage) => void) | null = null;
    let failNext = false;
    let unauthorizedNext = false;
    let missingNext = false;

    const listThreads = vi.fn(
      async (params?: {
        q?: string;
        kind?: string;
        state?: string;
        limit?: number;
        before?: string;
      }): Promise<DebugThreadPage> => {
        calls.push(params);
        if (unauthorizedNext) {
          unauthorizedNext = false;
          throw new UnauthorizedError();
        }
        if (missingNext) {
          missingNext = false;
          throw new NotFoundError("Threads not found (404)");
        }
        if (failNext) {
          failNext = false;
          throw new ApiError(500, "debug store unavailable");
        }
        if (params?.before) return { items: [older], next_before: null };
        if (params?.q === "empty") return { items: [], next_before: null };
        if (params?.kind === "goal") {
          return { items: [goal], next_before: null };
        }
        if (calls.length === 1 && deferred) {
          return new Promise<DebugThreadPage>((resolve) => {
            deferred = resolve;
          });
        }
        return { items: [main], next_before: "2026-12-29T09:00:00Z" };
      },
    );
    const onUnauthorized = vi.fn();
    const client = fakeClient({
      listThreads: listThreads as CortexClient["listThreads"],
    });

    deferred = () => undefined;
    const initialPage = new Promise<DebugThreadPage>((resolve) => {
      deferred = resolve;
    });
    listThreads.mockImplementationOnce(async () => {
      calls.push({ limit: 50 });
      return initialPage;
    });

    const { container } = render(
      <DebugThreadsList client={client} onUnauthorized={onUnauthorized} />,
    );

    // Explicit loading skeleton while the first page is in flight.
    expect(screen.getByRole("status")).toHaveTextContent(/loading/i);
    expect(container.querySelectorAll(".skeleton").length).toBeGreaterThan(0);
    expect(screen.getByText(/7 days/)).toBeInTheDocument();
    expect(screen.getByText(/30 days/)).toBeInTheDocument();

    await act(async () => {
      deferred?.({ items: [main], next_before: "2026-12-29T09:00:00Z" });
      await flushMicrotasks();
    });

    expect(await screen.findByText("Main thread")).toBeInTheDocument();
    expect(calls[0]).toEqual({ limit: 50 });
    expect(screen.getByText("Summary of the main thread")).toBeInTheDocument();
    const firstRow = container.querySelector("[data-thread-id='thread-main-1']");
    expect(firstRow).not.toBeNull();
    expect(firstRow).toHaveTextContent("main");
    expect(firstRow).toHaveTextContent("active");
    expect(firstRow).toHaveTextContent("2");
    expect(firstRow).toHaveTextContent("1");
    expect(firstRow).toHaveTextContent(/2026-12-29/);

    // Load older appends via before=next_before.
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    expect(await screen.findByText("Older legacy thread")).toBeInTheDocument();
    expect(screen.getByText("Main thread")).toBeInTheDocument();
    expect(calls[calls.length - 1]).toMatchObject({
      before: "2026-12-29T09:00:00Z",
      limit: 50,
    });
    expect(screen.queryByRole("button", { name: "Load older" })).toBeNull();

    // Kind chips.
    const kindGroup = screen.getByRole("group", { name: /kind/i });
    for (const kind of ["all", "main", "topic", "goal", "background", "legacy"]) {
      expect(
        within(kindGroup).getByRole("button", { name: new RegExp(`^${kind}$`) }),
      ).toBeInTheDocument();
    }
    fireEvent.click(within(kindGroup).getByRole("button", { name: "goal" }));
    expect(await screen.findByText("Audit billing")).toBeInTheDocument();
    expect(calls[calls.length - 1]).toMatchObject({ kind: "goal", limit: 50 });

    // State chips.
    const stateGroup = screen.getByRole("group", { name: /state/i });
    for (const state of ["all", "created", "active", "idle", "ended"]) {
      expect(
        within(stateGroup).getByRole("button", {
          name: new RegExp(`^${state}$`),
        }),
      ).toBeInTheDocument();
    }
    fireEvent.click(within(stateGroup).getByRole("button", { name: "idle" }));
    await waitFor(() => {
      expect(calls[calls.length - 1]).toMatchObject({
        kind: "goal",
        state: "idle",
        limit: 50,
      });
    });

    // Search sends q together with the active kind/state filters.
    fireEvent.change(screen.getByLabelText("Search threads"), {
      target: { value: "billing" },
    });
    await waitFor(() => {
      expect(calls[calls.length - 1]).toMatchObject({
        q: "billing",
        kind: "goal",
        state: "idle",
      });
    });

    // Reset filters to all.
    fireEvent.click(within(kindGroup).getByRole("button", { name: "all" }));
    fireEvent.click(within(stateGroup).getByRole("button", { name: "all" }));
    fireEvent.change(screen.getByLabelText("Search threads"), {
      target: { value: "" },
    });
    await waitFor(() => {
      expect(calls[calls.length - 1]).toEqual({ limit: 50 });
    });

    // Empty state.
    fireEvent.change(screen.getByLabelText("Search threads"), {
      target: { value: "empty" },
    });
    expect(
      await screen.findByText(/No hidden threads match the current filters/i),
    ).toBeInTheDocument();

    // Error state with explicit Retry.
    failNext = true;
    fireEvent.change(screen.getByLabelText("Search threads"), {
      target: { value: "boom" },
    });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not load hidden threads/i);
    const retry = within(alert).getByRole("button", { name: "Retry" });
    fireEvent.click(retry);
    expect(await screen.findByText("Main thread")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();

    // Explicit 404 state.
    missingNext = true;
    fireEvent.change(screen.getByLabelText("Search threads"), {
      target: { value: "missing" },
    });
    expect(await screen.findByText(/404/)).toBeInTheDocument();

    // 401 defers to the parent token gate.
    unauthorizedNext = true;
    fireEvent.change(screen.getByLabelText("Search threads"), {
      target: { value: "unauthorized" },
    });
    await waitFor(() => {
      expect(onUnauthorized).toHaveBeenCalledTimes(1);
    });
    expect(onUnauthorized.mock.calls[0][0]).toBeInstanceOf(UnauthorizedError);
  });

  it("thread detail runs and hidden transcript", async () => {
    const goalDetail: DebugThreadDetail = {
      thread: thread({
        id: "thread-goal",
        conversation_id: "conv-42",
        kind: "goal",
        state: "idle",
        title: "Audit billing",
        summary: "Hidden goal summary text",
        message_count: 2,
        run_count: 2,
        last_activity_at: "2026-12-29T10:00:00Z",
      }),
      runs: [
        run({
          id: "run-older-1111",
          thread_id: "thread-goal",
          kind: "goal",
          status: "completed",
          started_at: "2026-12-28T10:00:00Z",
          latency_ms: 2000,
          total_tokens: 100,
        }),
        run({
          id: "run-newer-2222",
          thread_id: "thread-goal",
          kind: "goal",
          status: "failed",
          stop_reason: "error",
          started_at: "2026-12-29T10:00:00Z",
          latency_ms: 1234,
          total_tokens: 300,
          error: "goal failed",
        }),
      ],
      messages: [
        {
          id: "msg-1",
          thread_id: "thread-goal",
          run_id: "run-newer-2222",
          role: "assistant",
          content: "INTERNAL GOAL TRANSCRIPT invoice issue",
          tool_calls: [{ id: "call-7", name: "shell", arguments: { cmd: "ls" } }],
          tool_call_id: "call-7",
          created_at: "2026-12-29T10:00:00Z",
        },
      ],
      next_before: "2026-12-28T00:00:00Z",
    };
    const olderPage: DebugThreadDetail = {
      ...goalDetail,
      messages: [
        {
          id: "msg-0",
          thread_id: "thread-goal",
          run_id: "run-older-1111",
          role: "user",
          content: "OLDER GOAL TRANSCRIPT message",
          tool_calls: null,
          tool_call_id: null,
          created_at: "2026-12-27T10:00:00Z",
        },
        ...goalDetail.messages,
      ],
      next_before: null,
    };
    const backgroundDetail: DebugThreadDetail = {
      thread: thread({
        id: "thread-bg",
        kind: "background",
        state: "active",
        title: "Background worker",
        message_count: 1,
        run_count: 0,
      }),
      runs: [],
      messages: [
        {
          id: "msg-bg",
          thread_id: "thread-bg",
          run_id: null,
          role: "assistant",
          content: "BACKGROUND HIDDEN TRANSCRIPT detail",
          tool_calls: null,
          tool_call_id: null,
          created_at: "2026-12-29T11:00:00Z",
        },
      ],
    };
    const getThread = vi.fn(async (_id: string, _limit?: number, before?: string) =>
      before ? olderPage : goalDetail,
    );
    const onSelectRun = vi.fn();
    const client = fakeClient({
      getThread: getThread as CortexClient["getThread"],
    });

    const { container, unmount } = render(
      <ThreadDetailView
        client={client}
        threadId="thread-goal"
        onSelectRun={onSelectRun}
      />,
    );

    expect(await screen.findByText("Audit billing")).toBeInTheDocument();
    expect(getThread).toHaveBeenCalledWith("thread-goal", 50);
    // Summary card metadata.
    const summaryCard = screen.getByRole("region", { name: /thread summary/i });
    expect(summaryCard).toHaveTextContent("thread-goal");
    expect(summaryCard).toHaveTextContent("conv-42");
    expect(summaryCard).toHaveTextContent("goal");
    expect(summaryCard).toHaveTextContent("idle");
    expect(summaryCard).toHaveTextContent("2");
    expect(summaryCard).toHaveTextContent("Hidden goal summary text");
    expect(summaryCard).toHaveTextContent(/2026-12-29/);

    // Runs sorted newest-first, each selecting the run.
    const runNodes = container.querySelectorAll("[data-run-id]");
    expect(runNodes).toHaveLength(2);
    expect(runNodes[0]).toHaveAttribute("data-run-id", "run-newer-2222");
    expect(runNodes[1]).toHaveAttribute("data-run-id", "run-older-1111");
    expect(runNodes[0]).toHaveTextContent("failed");
    expect(runNodes[0]).toHaveTextContent(/1\.2 s|1234 ms/);
    fireEvent.click(within(runNodes[0] as HTMLElement).getByText(/run-newer-2222/));
    expect(onSelectRun).toHaveBeenCalledWith("thread-goal", "run-newer-2222");

    // Hidden internal transcript includes role, content, tool calls and tool_call_id.
    const transcript = screen.getByRole("list", { name: /internal transcript/i });
    expect(within(transcript).getByText("INTERNAL GOAL TRANSCRIPT invoice issue"))
      .toBeInTheDocument();
    expect(within(transcript).getByText("call-7")).toBeInTheDocument();
    expect(transcript).toHaveTextContent(/shell/);

    // Transcript pagination uses before=next_before when supported.
    fireEvent.click(screen.getByRole("button", { name: "Load older" }));
    expect(
      await screen.findByText("OLDER GOAL TRANSCRIPT message"),
    ).toBeInTheDocument();
    expect(getThread).toHaveBeenLastCalledWith(
      "thread-goal",
      50,
      "2026-12-28T00:00:00Z",
    );
    expect(screen.getByText("INTERNAL GOAL TRANSCRIPT invoice issue"))
      .toBeInTheDocument();

    unmount();

    // Hidden background transcript renders too.
    const backgroundClient = fakeClient({
      getThread: vi.fn(async () => backgroundDetail) as CortexClient["getThread"],
    });
    const backgroundView = render(
      <ThreadDetailView client={backgroundClient} threadId="thread-bg" />,
    );
    expect(
      await screen.findByText("BACKGROUND HIDDEN TRANSCRIPT detail"),
    ).toBeInTheDocument();
    backgroundView.unmount();

    // Missing thread shows an explicit 404 state.
    const missingClient = fakeClient({
      getThread: vi.fn(async () => {
        throw new NotFoundError("Thread not found (404)");
      }) as CortexClient["getThread"],
    });
    render(<ThreadDetailView client={missingClient} threadId="missing" />);
    expect(
      await screen.findByText(/Thread not found \(404\)/i),
    ).toBeInTheDocument();

    // Deep link restores the thread + run selection from the URL.
    const route = parseRoute(
      "/console/debug/threads/thread-goal",
      "?run=run-newer-2222",
    );
    expect(route).toEqual({
      name: "debug",
      threadId: "thread-goal",
      runId: "run-newer-2222",
    });
    const deepClient = fakeClient({
      getThread: vi.fn(async () => goalDetail) as CortexClient["getThread"],
      getRun: vi.fn(async () => run({ id: "run-newer-2222" })) as CortexClient["getRun"],
      listRunEvents: vi.fn(async (): Promise<DebugEventPage> => ({
        events: [event(1, "run_started", { kind: "goal" })],
        next_after_seq: 1,
      })),
    });
    const deepView = render(
      <DebugPanel
        client={deepClient}
        threadId={route.name === "debug" ? route.threadId : undefined}
        runId={route.name === "debug" ? route.runId : undefined}
      />,
    );
    expect(await screen.findByText("Audit billing")).toBeInTheDocument();
    expect(
      await screen.findByRole("region", { name: /run summary/i }),
    ).toBeInTheDocument();
    expect(deepClient.listRunEvents).toHaveBeenCalledWith(
      "run-newer-2222",
      0,
      500,
    );
    const selectedRun = deepView.container.querySelector(
      "[data-run-id='run-newer-2222']",
    );
    expect(selectedRun).not.toBeNull();
    expect(selectedRun).toHaveAttribute("aria-current", "true");
  });

  it("run timeline all event types and payload viewer", async () => {
    const events: DebugEvent[] = [
      event(3, "context_assembled", {
        blocks: [
          {
            name: "messages",
            count: 12,
            item_count: 12,
            truncated: true,
            drop_reason: "max_messages=10",
          },
          {
            name: "summary",
            count: 0,
            truncated: false,
            drop_reason: "no_summary",
          },
          {
            name: "facts",
            count: 3,
            truncated: false,
            drop_reason: null,
          },
        ],
        degraded_dimensions: ["memory"],
      }),
      event(1, "run_started", {
        kind: "chat",
        status: "running",
        goal_id: "goal-7",
      }),
      event(4, "prompt", {
        model: "gpt-test",
        messages: [{ role: "user", content: "hello" }],
        tools: ["shell", "read_file"],
        system_context: ["sys"],
      }),
      event(2, "thread_routed", {
        from_thread_id: "thread-main-1",
        to_thread_id: "thread-goal",
        reason: "topic_router",
        created_thread: true,
        degraded: false,
      }),
      event(5, "model_response", {
        model: "gpt-test",
        decision: "tool_calls",
        text: "assistant text",
        reasoning: "reasoning trace",
        latency_ms: 850,
        usage: { prompt_tokens: 11, completion_tokens: 22, total_tokens: 33 },
        tool_calls: [{ id: "c1", name: "shell", arguments: { cmd: "ls" } }],
      }),
      event(6, "tool_start", {
        tool_name: "shell",
        tool_call_id: "call-1",
        arguments: { cmd: "ls -la" },
      }),
      event(7, "tool_done", {
        tool_name: "shell",
        tool_call_id: "call-1",
        success: true,
        output: "<script>alert(1)</script> file.txt",
        error: null,
        duration_ms: 42,
      }),
      event(8, "consent_requested", {
        tool_name: "fs_write",
        tool_call_id: "call-2",
        question: "Write file?",
        options: ["approve", "approve for this session", "deny"],
      }),
      event(9, "consent_resolved", {
        decision: "approve",
        answer: "approve",
        tool_name: "fs_write",
        success: true,
      }),
      event(10, "thread_summary_updated", {
        chars: 128,
        summary_through_message_id: "msg-9",
        truncated: false,
      }),
      event(11, "error", {
        code: "max_iterations",
        error: "too many iterations",
      }),
      event(12, "run_finished", {
        status: "failed",
        stop_reason: "error",
        latency_ms: 1234,
        prompt_tokens: 10,
        completion_tokens: 20,
        total_tokens: 30,
        usage: { prompt_tokens: 10, completion_tokens: 20, total_tokens: 30 },
        error: "boom",
      }),
    ];
    const runRecord = run({
      status: "failed",
      stop_reason: "error",
      kind: "chat",
      latency_ms: 1234,
      prompt_tokens: 10,
      completion_tokens: 20,
      total_tokens: 30,
      error: "boom",
      goal_id: "goal-7",
    });
    const getRun = vi.fn(async () => runRecord);
    const listRunEvents = vi.fn(async (): Promise<DebugEventPage> => ({
      events,
      next_after_seq: 12,
    }));
    const client = fakeClient({
      getRun: getRun as CortexClient["getRun"],
      listRunEvents: listRunEvents as CortexClient["listRunEvents"],
    });
    const writeText = vi.fn(async (_text: string) => undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });

    const { container, unmount } = render(
      <DebugRunDetail client={client} runId="run-1" />,
    );

    expect(await screen.findByText("run-1")).toBeInTheDocument();
    expect(getRun).toHaveBeenCalledWith("run-1");
    expect(listRunEvents).toHaveBeenCalledWith("run-1", 0, 500);

    // Run header.
    const header = screen.getByRole("region", { name: /run summary/i });
    expect(header).toHaveTextContent(/failed/);
    expect(header).toHaveTextContent(/error/);
    expect(header).toHaveTextContent(/chat/);
    expect(header).toHaveTextContent(/1\.2 s|1234 ms/);
    expect(header).toHaveTextContent(/10/);
    expect(header).toHaveTextContent(/20/);
    expect(header).toHaveTextContent(/30/);
    expect(header).toHaveTextContent(/boom/);
    expect(header).toHaveTextContent(/goal-7/);
    expect(screen.getByText(/7 days/)).toBeInTheDocument();
    expect(screen.getByText(/30 days/)).toBeInTheDocument();

    // Timeline is ordered by seq even when the API returned rows out of order.
    const rows = container.querySelectorAll("[data-event-type]");
    expect(rows).toHaveLength(EVENT_TYPES.length);
    expect(Array.from(rows).map((row) => row.getAttribute("data-event-type"))).toEqual(
      [...EVENT_TYPES],
    );
    for (const row of Array.from(rows)) {
      expect(row.textContent ?? "").not.toBe("");
    }

    const rowFor = (type: string): HTMLElement => {
      const row = container.querySelector(
        `[data-event-type="${type}"]`,
      ) as HTMLElement | null;
      expect(row).not.toBeNull();
      return row as HTMLElement;
    };

    // All twelve typed summaries with their readable fields.
    expect(rowFor("run_started")).toHaveTextContent(/Run started/i);
    expect(rowFor("run_started")).toHaveTextContent(/chat/);
    expect(rowFor("thread_routed")).toHaveTextContent(/Thread routed/i);
    expect(rowFor("thread_routed")).toHaveTextContent(/topic_router/);
    expect(rowFor("thread_routed")).toHaveTextContent(/thread-goal/);

    const contextRow = rowFor("context_assembled");
    expect(contextRow).toHaveTextContent(/Context assembled/i);
    const manifestTable = contextRow.querySelector("table");
    expect(manifestTable).not.toBeNull();
    expect(manifestTable).toHaveTextContent(/messages/);
    expect(manifestTable).toHaveTextContent(/12/);
    expect(manifestTable).toHaveTextContent(/max_messages=10/);
    expect(manifestTable).toHaveTextContent(/no_summary/);
    expect(manifestTable).toHaveTextContent(/facts/);
    expect(contextRow).toHaveTextContent(/memory/);

    const promptRow = rowFor("prompt");
    expect(promptRow).toHaveTextContent(/Prompt/i);
    expect(promptRow).toHaveTextContent(/gpt-test/);
    expect(promptRow).toHaveTextContent(/1 messages|1 message/);
    expect(promptRow).toHaveTextContent(/2 tools|shell/);

    const modelRow = rowFor("model_response");
    expect(modelRow).toHaveTextContent(/Model response/i);
    expect(modelRow).toHaveTextContent(/tool_calls/);
    expect(modelRow).toHaveTextContent(/reasoning trace/);
    expect(modelRow).toHaveTextContent(/assistant text/);
    expect(modelRow).toHaveTextContent(/33/);
    expect(modelRow).toHaveTextContent(/850 ms/);

    const toolStartRow = rowFor("tool_start");
    expect(toolStartRow).toHaveTextContent(/Tool start/i);
    expect(toolStartRow).toHaveTextContent(/shell/);
    expect(toolStartRow).toHaveTextContent(/call-1/);
    expect(toolStartRow).toHaveTextContent(/"cmd":"ls -la"/);

    const toolDoneRow = rowFor("tool_done");
    expect(toolDoneRow).toHaveTextContent(/Tool done/i);
    expect(toolDoneRow).toHaveTextContent(/shell/);
    expect(toolDoneRow).toHaveTextContent(/call-1/);
    expect(toolDoneRow).toHaveTextContent(/success/i);
    expect(toolDoneRow).toHaveTextContent(/file\.txt/);
    expect(toolDoneRow).toHaveTextContent(/42 ms/);

    const consentRequestedRow = rowFor("consent_requested");
    expect(consentRequestedRow).toHaveTextContent(/Consent requested/i);
    expect(consentRequestedRow).toHaveTextContent(/fs_write/);
    expect(consentRequestedRow).toHaveTextContent(/Write file\?/);
    expect(consentRequestedRow).toHaveTextContent(/approve for this session/);

    const consentResolvedRow = rowFor("consent_resolved");
    expect(consentResolvedRow).toHaveTextContent(/Consent resolved/i);
    expect(consentResolvedRow).toHaveTextContent(/approve/);

    const summaryRow = rowFor("thread_summary_updated");
    expect(summaryRow).toHaveTextContent(/Thread summary updated/i);
    expect(summaryRow).toHaveTextContent(/128/);
    expect(summaryRow).toHaveTextContent(/msg-9/);

    const errorRow = rowFor("error");
    expect(errorRow).toHaveTextContent(/Error/i);
    expect(errorRow).toHaveTextContent(/max_iterations/);
    expect(errorRow).toHaveTextContent(/too many iterations/);

    const finishedRow = rowFor("run_finished");
    expect(finishedRow).toHaveTextContent(/Run finished/i);
    expect(finishedRow).toHaveTextContent(/failed/);
    expect(finishedRow).toHaveTextContent(/error/);
    expect(finishedRow).toHaveTextContent(/1\.2 s|1234 ms/);
    expect(finishedRow).toHaveTextContent(/30/);

    // Raw JSON payload viewer renders escaped text, never HTML.
    const viewer = within(rowFor("tool_done"));
    const summaryToggle = viewer.getByText("Raw JSON");
    expect(summaryToggle).toBeInTheDocument();
    const pre = rowFor("tool_done").querySelector("pre");
    expect(pre).not.toBeNull();
    expect(pre?.textContent ?? "").toContain("<script>alert(1)</script>");
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();

    // Copy button copies the raw JSON text.
    const copyButton = within(rowFor("tool_done")).getByRole("button", {
      name: "Copy",
    });
    fireEvent.click(copyButton);
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledTimes(1);
    });
    expect(writeText.mock.calls[0][0]).toContain("<script>alert(1)</script>");
    expect(
      within(rowFor("tool_done")).getByRole("button", { name: "Copied" }),
    ).toBeInTheDocument();

    // Event-type filter chips filter client-side.
    const typeGroup = screen.getByRole("group", { name: /event type/i });
    for (const type of ["all", ...EVENT_TYPES]) {
      expect(
        within(typeGroup).getByRole("button", {
          name: new RegExp(`^${type}$`),
        }),
      ).toBeInTheDocument();
    }
    fireEvent.click(within(typeGroup).getByRole("button", { name: "tool_done" }));
    expect(container.querySelectorAll("[data-event-type]")).toHaveLength(1);
    expect(
      container.querySelector("[data-event-type]")?.getAttribute("data-event-type"),
    ).toBe("tool_done");
    fireEvent.click(within(typeGroup).getByRole("button", { name: "all" }));
    expect(container.querySelectorAll("[data-event-type]")).toHaveLength(12);

    // Free-text filter searches event type + JSON payload.
    const textFilter = screen.getByLabelText("Filter events");
    fireEvent.change(textFilter, { target: { value: "shell" } });
    const shellRows = Array.from(container.querySelectorAll("[data-event-type]")).map(
      (row) => row.getAttribute("data-event-type"),
    );
    expect(shellRows).toContain("tool_start");
    expect(shellRows).toContain("tool_done");
    expect(shellRows).not.toContain("run_started");

    fireEvent.change(textFilter, { target: { value: "consent_resolved" } });
    expect(container.querySelectorAll("[data-event-type]")).toHaveLength(1);
    expect(
      container.querySelector("[data-event-type]")?.getAttribute("data-event-type"),
    ).toBe("consent_resolved");

    fireEvent.change(textFilter, { target: { value: "no-such-payload-value" } });
    expect(container.querySelectorAll("[data-event-type]")).toHaveLength(0);
    expect(screen.getByText(/No events match the current filters/i))
      .toBeInTheDocument();

    // Missing run shows an explicit 404 state.
    unmount();
    const missingRunClient = fakeClient({
      getRun: vi.fn(async () => {
        throw new NotFoundError("Run not found (404)");
      }) as CortexClient["getRun"],
      listRunEvents: vi.fn(async () => {
        throw new NotFoundError("Run not found (404)");
      }) as CortexClient["listRunEvents"],
    });
    render(<DebugRunDetail client={missingRunClient} runId="run-missing" />);
    expect(await screen.findByText(/Run not found \(404\)/i))
      .toBeInTheDocument();
  });

  it("live tail stops on terminal status", async () => {
    vi.useFakeTimers();

    // Polls only while running and visible; updates the cursor and appends.
    setVisibility("visible");
    const getRun = vi.fn(async () => run({ status: "running" }));
    const listRunEvents = vi
      .fn()
      .mockResolvedValueOnce({
        events: [event(1, "run_started", { kind: "chat" })],
        next_after_seq: 1,
      })
      .mockResolvedValueOnce({
        events: [event(2, "tool_start", { tool_name: "shell" })],
        next_after_seq: 2,
      })
      .mockResolvedValueOnce({
        events: [
          event(3, "run_finished", {
            status: "completed",
            stop_reason: "responded",
            latency_ms: 10,
            prompt_tokens: 1,
            completion_tokens: 2,
            total_tokens: 3,
          }),
        ],
        next_after_seq: 3,
      });
    const client = fakeClient({
      getRun: getRun as CortexClient["getRun"],
      listRunEvents: listRunEvents as CortexClient["listRunEvents"],
    });

    const { unmount } = render(
      <DebugRunDetail client={client} runId="run-1" pollIntervalMs={2000} />,
    );

    await act(async () => {
      await flushMicrotasks();
    });
    expect(listRunEvents).toHaveBeenCalledTimes(1);
    expect(listRunEvents.mock.calls[0]).toEqual(["run-1", 0, 500]);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1999);
    });
    expect(listRunEvents).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
      await flushMicrotasks();
    });
    expect(listRunEvents).toHaveBeenCalledTimes(2);
    expect(listRunEvents.mock.calls[1][0]).toBe("run-1");
    expect(listRunEvents.mock.calls[1][1]).toBe(1);
    expect(screen.getByText(/Tool start/i)).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
      await flushMicrotasks();
    });
    expect(listRunEvents).toHaveBeenCalledTimes(3);
    expect(listRunEvents.mock.calls[2][1]).toBe(2);
    expect(screen.getByText(/Run finished/i)).toBeInTheDocument();

    // Terminal status completed stops further polling.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10000);
      await flushMicrotasks();
    });
    expect(listRunEvents).toHaveBeenCalledTimes(3);
    unmount();

    // Hidden document pauses the live tail; becoming visible resumes it.
    setVisibility("hidden");
    const hiddenList = vi.fn(async (): Promise<DebugEventPage> => ({
      events: [event(1, "run_started")],
      next_after_seq: 1,
    }));
    const hiddenClient = fakeClient({
      getRun: vi.fn(async () => run({ status: "running" })) as CortexClient["getRun"],
      listRunEvents: hiddenList as CortexClient["listRunEvents"],
    });
    const hiddenView = render(
      <DebugRunDetail client={hiddenClient} runId="run-1" pollIntervalMs={2000} />,
    );
    await act(async () => {
      await flushMicrotasks();
    });
    expect(hiddenList).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
      await flushMicrotasks();
    });
    expect(hiddenList).toHaveBeenCalledTimes(1);

    setVisibility("visible");
    await act(async () => {
      await flushMicrotasks();
    });
    expect(hiddenList.mock.calls.length).toBeGreaterThanOrEqual(2);
    hiddenView.unmount();

    // Initial terminal statuses never poll and unmount stops a running tail.
    for (const status of ["completed", "failed", "cancelled"]) {
      setVisibility("visible");
      const terminalEvents = vi.fn(async (): Promise<DebugEventPage> => ({
        events: [event(1, "run_started")],
        next_after_seq: 1,
      }));
      const terminalClient = fakeClient({
        getRun: vi.fn(async () => run({ status })) as CortexClient["getRun"],
        listRunEvents: terminalEvents as CortexClient["listRunEvents"],
      });
      const view = render(
        <DebugRunDetail
          client={terminalClient}
          runId="run-1"
          pollIntervalMs={2000}
        />,
      );
      await act(async () => {
        await flushMicrotasks();
      });
      expect(terminalEvents).toHaveBeenCalledTimes(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(8000);
        await flushMicrotasks();
      });
      expect(terminalEvents).toHaveBeenCalledTimes(1);
      view.unmount();
    }

    // Terminal run_finished payload statuses also stop the tail (failed/cancelled).
    for (const terminal of ["failed", "cancelled"]) {
      setVisibility("visible");
      const tailEvents = vi
        .fn()
        .mockResolvedValueOnce({
          events: [event(1, "run_started")],
          next_after_seq: 1,
        })
        .mockResolvedValueOnce({
          events: [
            event(2, "run_finished", {
              status: terminal,
              stop_reason: "error",
              latency_ms: 5,
            }),
          ],
          next_after_seq: 2,
        });
      const tailClient = fakeClient({
        getRun: vi.fn(async () => run({ status: "running" })) as CortexClient["getRun"],
        listRunEvents: tailEvents as CortexClient["listRunEvents"],
      });
      const view = render(
        <DebugRunDetail client={tailClient} runId="run-1" pollIntervalMs={2000} />,
      );
      await act(async () => {
        await flushMicrotasks();
      });
      expect(tailEvents).toHaveBeenCalledTimes(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
        await flushMicrotasks();
      });
      expect(tailEvents).toHaveBeenCalledTimes(2);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(8000);
        await flushMicrotasks();
      });
      expect(tailEvents).toHaveBeenCalledTimes(2);
      view.unmount();
    }

    // Unmount stops a running tail.
    setVisibility("visible");
    const runningEvents = vi.fn(async (): Promise<DebugEventPage> => ({
      events: [event(1, "run_started")],
      next_after_seq: 1,
    }));
    const runningClient = fakeClient({
      getRun: vi.fn(async () => run({ status: "running" })) as CortexClient["getRun"],
      listRunEvents: runningEvents as CortexClient["listRunEvents"],
    });
    const runningView = render(
      <DebugRunDetail client={runningClient} runId="run-1" pollIntervalMs={2000} />,
    );
    await act(async () => {
      await flushMicrotasks();
    });
    expect(runningEvents).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
      await flushMicrotasks();
    });
    expect(runningEvents).toHaveBeenCalledTimes(2);
    runningView.unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000);
      await flushMicrotasks();
    });
    expect(runningEvents).toHaveBeenCalledTimes(2);
  });
});
