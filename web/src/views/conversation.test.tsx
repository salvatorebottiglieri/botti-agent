import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { UnauthorizedError, type CortexClient } from "../api/client";
import type {
  ConversationPage,
  DebugThreadPage,
  PendingConsent,
  SseEventName,
  SseFrame,
} from "../api/types";
import { ConversationView } from "./ConversationView";
import { Shell } from "./Shell";

function page(overrides: Partial<ConversationPage> = {}): ConversationPage {
  return {
    conversation: {
      id: "conv-1",
      title: "Cortex",
      created_at: "2026-12-29T09:00:00Z",
    },
    turns: [],
    next_before: null,
    ...overrides,
  };
}

function fakeClient(overrides: Partial<CortexClient> = {}): CortexClient {
  return {
    getConversation: vi.fn(async () => page()),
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
    getRun: vi.fn(async () => {
      throw new Error("unused");
    }),
    listRunEvents: vi.fn(async () => ({ events: [], next_after_seq: null })),
    ...overrides,
  };
}

function frame(
  id: number,
  event: SseEventName,
  data: Record<string, unknown>,
): SseFrame {
  return { id, event, data };
}

const TURN_A = {
  thread_id: "thread-main",
  run_id: "run-1",
  thread_kind: "main",
  started_at: "2026-12-29T10:00:00Z",
  messages: [
    {
      id: "m1",
      role: "user",
      content: "hello",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-12-29T10:00:00Z",
    },
  ],
};

const TURN_A_PART = {
  ...TURN_A,
  started_at: "2026-12-29T10:01:00Z",
  messages: [
    {
      id: "m2",
      role: "assistant",
      content: "follow-up",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-12-29T10:01:00Z",
    },
  ],
};

const TURN_GOAL = {
  thread_id: "thread-goal",
  run_id: "run-2",
  thread_kind: "goal",
  started_at: "2026-12-29T10:02:00Z",
  messages: [
    {
      id: "m3",
      role: "assistant",
      content: "goal update",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-12-29T10:02:00Z",
    },
  ],
};

const TURN_LEGACY = {
  thread_id: "thread-legacy",
  run_id: "run-3",
  thread_kind: "legacy",
  started_at: "2026-12-28T10:00:00Z",
  messages: [
    {
      id: "m4",
      role: "assistant",
      content: "old legacy turn",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-12-28T10:00:00Z",
    },
  ],
};

const PENDING: PendingConsent = {
  conversation_id: "conv-1",
  thread_id: "thread-1",
  run_id: "run-1",
  tool_name: "fs_write_file",
  tool_call_id: "call-9",
  question: "Allow writing docs/specs/web-console.md?",
  options: ["approve", "approve for this session", "deny"],
};

describe("conversation view", () => {
  it("groups turns and pages without session list", async () => {
    const getConversation = vi.fn(async (_limit?: number, before?: string) => {
      if (before === "2026-12-29T09:00:00Z") {
        return page({ turns: [TURN_LEGACY], next_before: null });
      }
      return page({
        turns: [TURN_A, TURN_A_PART, TURN_GOAL],
        next_before: "2026-12-29T09:00:00Z",
      });
    });
    const client = fakeClient({
      getConversation: getConversation as CortexClient["getConversation"],
    });

    const { container } = render(<ConversationView client={client} />);

    expect(await screen.findByText("hello")).toBeInTheDocument();
    expect(screen.getByText("follow-up")).toBeInTheDocument();
    expect(screen.getByText("goal update")).toBeInTheDocument();
    // Same (thread_id, run_id) turns collapse into one group.
    const groups = container.querySelectorAll(".turn-group");
    expect(groups).toHaveLength(2);
    expect(groups[0]).toHaveTextContent("follow-up");
    expect(groups[0]).toHaveAttribute("data-thread-kind", "main");
    expect(groups[1]).toHaveAttribute("data-thread-kind", "goal");
    expect(screen.getByText("goal", { selector: ".badge" })).toBeInTheDocument();
    expect(screen.getByText("main", { selector: ".badge" })).toBeInTheDocument();
    // No session list and no session picker exists.
    expect(screen.queryByText(/new session/i)).toBeNull();
    expect(screen.queryByText(/session list/i)).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Load older" }));

    expect(await screen.findByText("old legacy turn")).toBeInTheDocument();
    expect(getConversation).toHaveBeenLastCalledWith(50, "2026-12-29T09:00:00Z");
    expect(container.querySelectorAll(".turn-group")).toHaveLength(3);
    expect(
      screen.getByText("legacy", { selector: ".badge" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load older" })).toBeNull();
  });

  it("agent status and hidden activity chip fails silently", async () => {
    const client = fakeClient({
      listThreads: vi.fn(async () => {
        throw new Error("debug unavailable");
      }),
      getConversation: vi.fn(async () => page()),
    });

    render(
      <Shell
        client={client}
        route={{ name: "conversation" }}
        theme="dark"
        status="ready"
        onNavigate={vi.fn()}
        onToggleTheme={vi.fn()}
        onForgetToken={vi.fn()}
      >
        <ConversationView client={client} />
      </Shell>,
    );

    expect(await screen.findByText("One conversation, always yours")).toBeInTheDocument();
    expect(screen.getByTestId("agent-status")).toHaveTextContent("ready");

    await waitFor(() => {
      expect(client.listThreads).toHaveBeenCalledWith({ state: "active", limit: 20 });
    });
    await waitFor(() => {
      expect(screen.queryByTestId("hidden-activity")).toBeNull();
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("streams chat without session_id and renders turn parts in order", async () => {
    const frames = [
      frame(1, "turn", {
        turn_id: "turn-live",
        thread_id: "thread-live",
        conversation_id: "conv-1",
        run_id: "run-live",
      }),
      frame(2, "thinking", { message: "plan" }),
      frame(3, "text", { delta: "Hello " }),
      frame(4, "text", { delta: "**world**" }),
      frame(5, "tool_start", { tool_name: "shell", tool_call_id: "call-1" }),
      frame(6, "tool_done", {
        tool_name: "shell",
        tool_call_id: "call-1",
        success: true,
        output: "ok",
        execution_time_ms: 42,
      }),
      frame(7, "ask_user", { question: "Which?", options: ["A", "B"] }),
      frame(8, "done", { final_message: "Which?" }),
    ];
    const streamChat = vi.fn(
      async (_message: string, onFrame: (f: SseFrame) => void) => {
        for (const item of frames) onFrame(item);
      },
    );
    const getConversation = vi.fn(async () => page());
    const statusSpy = vi.fn();
    const client = fakeClient({
      streamChat: streamChat as CortexClient["streamChat"],
      getConversation: getConversation as CortexClient["getConversation"],
    });

    render(
      <ConversationView client={client} onStatusChange={statusSpy} />,
    );

    const composer = await screen.findByLabelText("Message");
    fireEvent.change(composer, { target: { value: "Run it" } });
    fireEvent.keyDown(composer, { key: "Enter" });

    await waitFor(() => {
      expect(streamChat).toHaveBeenCalledTimes(1);
    });
    expect(streamChat.mock.calls[0][0]).toBe("Run it");
    expect(streamChat.mock.calls[0]).toHaveLength(2);

    expect(await screen.findByText("plan")).toBeInTheDocument();
    expect(screen.getByText("world").tagName).toBe("STRONG");
    expect(screen.getByText("shell")).toBeInTheDocument();
    expect(screen.getByText("success")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /shell/i }));
    expect(await screen.findByText("ok")).toBeInTheDocument();
    expect(screen.getByText(/42 ms/)).toBeInTheDocument();
    expect(screen.getByText("Which?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "A" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "B" })).toBeInTheDocument();
    // done's final_message equals the ask_user question: no duplicate text part.
    expect(screen.getAllByText("Which?")).toHaveLength(1);

    expect(statusSpy).toHaveBeenCalledWith("thinking");
    expect(statusSpy).toHaveBeenCalledWith("answer");
    expect(statusSpy).toHaveBeenCalledWith("running tool");
    expect(statusSpy).toHaveBeenCalledWith("waiting answer");
    expect(statusSpy).toHaveBeenCalledWith("ready");
    await waitFor(() => {
      expect(getConversation).toHaveBeenCalledTimes(2);
    });
  });

  it("ask_user free text from the composer marks the card answered", async () => {
    const streamChat = vi
      .fn()
      .mockImplementationOnce(async (_message: string, onFrame: (f: SseFrame) => void) => {
        onFrame(frame(1, "turn", { turn_id: "turn-ask", thread_id: "thread-a", run_id: "run-a" }));
        onFrame(frame(2, "ask_user", { question: "Which?", options: ["A", "B"] }));
      })
      .mockImplementationOnce(async (_message: string, onFrame: (f: SseFrame) => void) => {
        onFrame(frame(1, "turn", { turn_id: "turn-answer", thread_id: "thread-a", run_id: "run-b" }));
        onFrame(frame(2, "done", { final_message: "noted" }));
      });
    const client = fakeClient({
      streamChat: streamChat as CortexClient["streamChat"],
    });

    render(<ConversationView client={client} />);

    const composer = await screen.findByLabelText("Message");
    fireEvent.change(composer, { target: { value: "First question" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const card = await screen.findByLabelText("Question from Cortex");
    expect(await screen.findByRole("button", { name: "A" })).toBeEnabled();

    await waitFor(() => {
      expect(composer).toBeEnabled();
    });
    fireEvent.change(composer, { target: { value: "My own words" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => {
      expect(streamChat).toHaveBeenCalledTimes(2);
    });
    expect(streamChat.mock.calls[1][0]).toBe("My own words");
    expect(await screen.findByText(/Answered: My own words/)).toBeInTheDocument();
    for (const button of Array.from(card.querySelectorAll("button"))) {
      expect(button).toBeDisabled();
    }
  });

  it("pending consent rehydrates and sends the exact label verbatim", async () => {
    const streamChat = vi.fn(
      async (_message: string, onFrame: (f: SseFrame) => void) => {
        onFrame(frame(1, "turn", { turn_id: "turn-c", thread_id: "thread-1", run_id: "run-c" }));
        onFrame(frame(2, "done", { final_message: "consent recorded" }));
      },
    );
    const onStatus = vi.fn();
    const client = fakeClient({
      getPendingConsent: vi.fn(async () => PENDING),
      streamChat: streamChat as CortexClient["streamChat"],
    });

    render(<ConversationView client={client} onStatusChange={onStatus} />);

    expect(
      await screen.findByText("Allow writing docs/specs/web-console.md?"),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(onStatus).toHaveBeenCalledWith("waiting consent");
    });
    const card = screen.getByLabelText("Consent request");
    const buttons = Array.from(card.querySelectorAll("button"));
    expect(buttons.map((button) => button.textContent)).toEqual([
      "approve",
      "approve for this session",
      "deny",
    ]);
    expect(streamChat).not.toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole("button", { name: "approve for this session" }),
    );

    await waitFor(() => {
      expect(streamChat).toHaveBeenCalledTimes(1);
    });
    expect(streamChat.mock.calls[0][0]).toBe("approve for this session");
    for (const button of buttons) expect(button).toBeDisabled();
    expect(screen.getByText(/Answered: approve for this session/)).toBeInTheDocument();
    // The frozen card stays in the conversation and refuses a second answer.
    fireEvent.click(buttons[2]);
    expect(streamChat).toHaveBeenCalledTimes(1);
    expect(
      screen.getByText("Allow writing docs/specs/web-console.md?"),
    ).toBeInTheDocument();
  });

  it("pending consent 404 shows no card and 401 reaches the gate", async () => {
    const client404 = fakeClient({
      getPendingConsent: vi.fn(async () => null),
    });
    const { unmount } = render(<ConversationView client={client404} />);
    expect(await screen.findByLabelText("Message")).toBeInTheDocument();
    expect(screen.queryByLabelText("Consent request")).toBeNull();
    unmount();

    const onUnauthorized = vi.fn();
    const client401 = fakeClient({
      getPendingConsent: vi.fn(async () => {
        throw new UnauthorizedError();
      }),
    });
    render(
      <ConversationView client={client401} onUnauthorized={onUnauthorized} />,
    );
    await waitFor(() => {
      expect(onUnauthorized).toHaveBeenCalledTimes(1);
    });
  });

  it("transport cut offers Reconnect and resumes after the cursor without resend", async () => {
    const streamChat = vi.fn(
      async (_message: string, onFrame: (f: SseFrame) => void) => {
        onFrame(
          frame(1, "turn", {
            turn_id: "turn-77",
            thread_id: "thread-x",
            conversation_id: "conv-1",
            run_id: "run-x",
          }),
        );
        onFrame(frame(2, "text", { delta: "partial" }));
        throw new TypeError("network cut");
      },
    );
    const resumeStream = vi.fn(
      async (_turnId: string, _after: number, onFrame: (f: SseFrame) => void) => {
        onFrame(frame(2, "text", { delta: "DUPLICATE" }));
        onFrame(frame(3, "text", { delta: " more" }));
        onFrame(frame(4, "done", { final_message: "partial more" }));
      },
    );
    const getConversation = vi.fn(async () => page());
    const client = fakeClient({
      streamChat: streamChat as CortexClient["streamChat"],
      resumeStream: resumeStream as CortexClient["resumeStream"],
      getConversation: getConversation as CortexClient["getConversation"],
    });

    render(<ConversationView client={client} />);

    const composer = await screen.findByLabelText("Message");
    fireEvent.change(composer, { target: { value: "start" } });
    fireEvent.keyDown(composer, { key: "Enter" });

    expect(await screen.findByRole("button", { name: "Reconnect" })).toBeInTheDocument();
    expect(streamChat).toHaveBeenCalledTimes(1);
    expect(await screen.findByText("partial")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));

    await waitFor(() => {
      expect(resumeStream).toHaveBeenCalledTimes(1);
    });
    expect(resumeStream.mock.calls[0][0]).toBe("turn-77");
    expect(resumeStream.mock.calls[0][1]).toBe(2);
    expect(resumeStream.mock.calls[0]).toHaveLength(3);
    expect(await screen.findByText("partial more")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(streamChat).toHaveBeenCalledTimes(1);
    await waitFor(() => {
      expect(getConversation).toHaveBeenCalledTimes(2);
    });
  });
});
