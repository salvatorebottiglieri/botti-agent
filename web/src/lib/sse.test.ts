import { describe, expect, it, vi } from "vitest";
import { createClient } from "../api/client";
import type { SseFrame } from "../api/types";
import { readSseStream } from "../api/sse";
import { applyFrame, emptyTurn } from "../state/turn";

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

function byteStream(text: string, chunkSize: number): ReadableStream<Uint8Array> {
  const bytes = new TextEncoder().encode(text);
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (let index = 0; index < bytes.length; index += chunkSize) {
        controller.enqueue(bytes.slice(index, index + chunkSize));
      }
      controller.close();
    },
  });
}

describe("sse", () => {
  it("frames in order and turn ids captured", async () => {
    const payload = [
      "id: 1\nevent: turn\ndata: {\"turn_id\":\"turn-1\",\"thread_id\":\"thread-1\",",
      "\"conversation_id\":\"conv-1\",\"run_id\":\"run-1\"}\n\n",
      "id: 2\nevent: thinking\ndata: {\"message\":\ndata: \"hmm ✓\"}\n\n",
      "event: heartbeat\ndata: {\"ignored\":true}\n\n",
      "id: 3\nevent: text\ndata: {\"delta\":\"Hel\"}\n\n",
      "id: 4\nevent: text\ndata: {\"delta\":\"lo\"}\n\n",
    ].join("");
    // One byte at a time exercises UTF-8 boundaries and split frame lines.
    const frames: SseFrame[] = [];
    await readSseStream(byteStream(payload, 1), (frame) => frames.push(frame));

    expect(frames.map((frame) => frame.id)).toEqual([1, 2, 3, 4]);
    expect(frames.map((frame) => frame.event)).toEqual([
      "turn",
      "thinking",
      "text",
      "text",
    ]);
    expect(frames[0].data).toMatchObject({
      turn_id: "turn-1",
      thread_id: "thread-1",
      conversation_id: "conv-1",
      run_id: "run-1",
    });
    expect(frames[1].data).toEqual({ message: "hmm ✓" });

    let turn = emptyTurn();
    for (const frame of frames.slice(0, 3)) turn = applyFrame(turn, frame);
    expect(turn.turnId).toBe("turn-1");
    expect(turn.threadId).toBe("thread-1");
    expect(turn.conversationId).toBe("conv-1");
    expect(turn.runId).toBe("run-1");
    expect(turn.lastSeq).toBe(3);
  });

  it("resume replays after cursor without resend", async () => {
    const calls: { url: string; init: RequestInit | undefined }[] = [];
    const fetchImpl = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), init });
        return new Response(
          streamOf([
            "id: 1\nevent: text\ndata: {\"delta\":\"a\"}\n\n",
            "id: 2\nevent: text\ndata: {\"delta\":\"b\"}\n\n",
            "id: 3\nevent: done\ndata: {\"final_message\":\"ab\"}\n\n",
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        );
      },
    );
    const client = createClient("token", fetchImpl as unknown as typeof fetch);
    const frames: SseFrame[] = [];

    await client.resumeStream("turn-7", 2, (frame) => frames.push(frame));

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("/chat/stream/resume?turn_id=turn-7&after=2");
    expect(calls[0].init?.method).toBe("GET");
    expect(calls[0].init?.body).toBeUndefined();
    expect(calls[0].init?.headers).toMatchObject({
      Authorization: "Bearer token",
      Accept: "text/event-stream",
    });
    expect(frames.map((frame) => frame.id)).toEqual([3]);
    expect(frames[0].event).toBe("done");
  });

  it("streams chat as a message-only POST", async () => {
    const calls: { url: string; init: RequestInit | undefined }[] = [];
    const fetchImpl = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), init });
        return new Response(
          streamOf([
            "id: 1\nevent: turn\ndata: {\"turn_id\":\"t1\"}\n\n",
            "id: 2\nevent: done\ndata: {\"final_message\":\"ok\"}\n\n",
          ]),
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        );
      },
    );
    const client = createClient("token", fetchImpl as unknown as typeof fetch);
    const frames: SseFrame[] = [];

    await client.streamChat("hello", (frame) => frames.push(frame));

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("/chat/stream");
    expect(calls[0].init?.method).toBe("POST");
    expect(calls[0].init?.headers).toMatchObject({
      Authorization: "Bearer token",
      Accept: "text/event-stream",
      "Content-Type": "application/json",
    });
    expect(calls[0].init?.body).toBe(JSON.stringify({ message: "hello" }));
    expect(frames.map((frame) => frame.event)).toEqual(["turn", "done"]);
  });
});
