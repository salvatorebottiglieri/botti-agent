import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, type CortexClient } from "../api/client";
import type { DebugThreadPage, SseFrame } from "../api/types";
import { ConversationView } from "./ConversationView";
import { ErrorPart } from "./ErrorPart";

function fakeClient(overrides: Partial<CortexClient> = {}): CortexClient {
  return {
    getConversation: vi.fn(async () => ({
      conversation: {
        id: "conv-1",
        title: "Cortex",
        created_at: "2026-12-29T09:00:00Z",
      },
      turns: [],
      next_before: null,
    })),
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

describe("error part", () => {
  it("error card retry is explicit", () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <ErrorPart
        message="The loop reached the iteration limit."
        code="max_iterations"
        onRetry={onRetry}
      />,
    );

    expect(onRetry).not.toHaveBeenCalled();
    expect(screen.getByText(/max_iterations/)).toBeInTheDocument();
    expect(
      screen.getByText("The loop reached the iteration limit."),
    ).toBeInTheDocument();

    rerender(
      <ErrorPart
        message="The loop reached the iteration limit."
        code="max_iterations"
        onRetry={onRetry}
      />,
    );
    expect(onRetry).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("HTTP failure renders inline error and retry only on click", async () => {
    const streamChat = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(500, "upstream unavailable"))
      .mockImplementationOnce(async (_message: string, onFrame: (f: SseFrame) => void) => {
        onFrame({
          id: 1,
          event: "turn",
          data: { turn_id: "turn-retry", thread_id: "thread-r", run_id: "run-r" },
        });
        onFrame({
          id: 2,
          event: "done",
          data: { final_message: "recovered" },
        });
      });
    const client = fakeClient({
      streamChat: streamChat as CortexClient["streamChat"],
    });

    render(<ConversationView client={client} />);

    const composer = await screen.findByLabelText("Message");
    fireEvent.change(composer, { target: { value: "try me" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByText("upstream unavailable")).toBeInTheDocument();
    expect(screen.getByText(/http_500/)).toBeInTheDocument();
    expect(streamChat).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(streamChat).toHaveBeenCalledTimes(2);
    });
    expect(streamChat.mock.calls[1][0]).toBe("try me");
    expect(await screen.findByText("recovered")).toBeInTheDocument();
  });
});
