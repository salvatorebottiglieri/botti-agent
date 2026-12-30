import { describe, expect, it, vi } from "vitest";
import {
  ApiError,
  createClient,
  NotFoundError,
  UnauthorizedError,
} from "./client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("client", () => {
  it("attaches bearer token and surfaces 401", async () => {
    const calls: { url: string; init: RequestInit | undefined }[] = [];
    const fetchImpl = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), init });
        if (String(input).startsWith("/conversation/pending-consent")) {
          return jsonResponse({ detail: { error: "unauthorized" } }, 401);
        }
        return jsonResponse({
          conversation: {
            id: "c1",
            title: "Cortex",
            created_at: "2026-12-29T10:00:00Z",
          },
          turns: [],
          next_before: null,
        });
      },
    );
    const client = createClient("secret-token", fetchImpl as unknown as typeof fetch);

    await client.getConversation(20);

    expect(calls[0].url).toBe("/conversation?limit=20");
    expect(calls[0].init?.headers).toMatchObject({
      Authorization: "Bearer secret-token",
    });

    await expect(client.getPendingConsent()).rejects.toBeInstanceOf(
      UnauthorizedError,
    );
    expect(calls[1].init?.headers).toMatchObject({
      Authorization: "Bearer secret-token",
    });

    const fetch404 = vi.fn(async () =>
      jsonResponse({ detail: { error: "not_found" } }, 404),
    );
    const missing = createClient("other-token", fetch404 as unknown as typeof fetch);
    await expect(missing.getPendingConsent()).resolves.toBeNull();
  });

  it("issues GET only for debug endpoints", async () => {
    const calls: {
      url: string;
      method: string | undefined;
      headers: Record<string, string>;
      body: BodyInit | null | undefined;
    }[] = [];
    const fetchImpl = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({
          url,
          method: init?.method,
          headers: (init?.headers as Record<string, string>) ?? {},
          body: init?.body,
        });
        if (url.startsWith("/debug/runs/") && url.includes("/events")) {
          return jsonResponse({
            events: [
              {
                id: 7,
                run_id: "run-1",
                conversation_id: "conv-1",
                thread_id: "thread-1",
                seq: 3,
                event_type: "tool_done",
                payload: { tool_name: "shell" },
                created_at: "2026-12-29T10:00:00Z",
              },
            ],
            next_after_seq: 3,
          });
        }
        if (url.startsWith("/debug/runs/")) {
          return jsonResponse({ run: { id: "run-1", status: "completed" } });
        }
        if (url.startsWith("/debug/threads/")) {
          return jsonResponse({
            thread: { id: "thread-1" },
            runs: [],
            messages: [],
          });
        }
        return jsonResponse({ items: [], next_before: null });
      },
    );
    const client = createClient("tok", fetchImpl as unknown as typeof fetch);

    await client.listThreads();
    await client.listThreads({
      q: "billing",
      kind: "goal",
      state: "active",
      limit: 20,
    });
    await client.getThread("thread-1");
    await client.getThread("thread-1", 10, "2026-12-29T09:00:00Z");
    const gotRun = await client.getRun("run-1");
    const eventPage = await client.listRunEvents("run-1", 5, 100);
    await client.listRunEvents("run-1");

    expect(calls.map((call) => call.method)).toEqual([
      "GET",
      "GET",
      "GET",
      "GET",
      "GET",
      "GET",
      "GET",
    ]);
    expect(calls.every((call) => call.body === undefined)).toBe(true);
    expect(
      calls.every((call) => call.headers.Authorization === "Bearer tok"),
    ).toBe(true);
    expect(calls.every((call) => call.headers.Accept === "application/json")).toBe(
      true,
    );
    expect(calls[0].url).toBe("/debug/threads");
    expect(calls[1].url).toBe(
      "/debug/threads?q=billing&kind=goal&state=active&limit=20",
    );
    expect(calls[2].url).toBe("/debug/threads/thread-1");
    expect(calls[3].url).toBe(
      "/debug/threads/thread-1?limit=10&before=2026-12-29T09%3A00%3A00Z",
    );
    expect(calls[4].url).toBe("/debug/runs/run-1");
    expect(calls[5].url).toBe("/debug/runs/run-1/events?after_seq=5&limit=100");
    expect(calls[6].url).toBe("/debug/runs/run-1/events?after_seq=0");
    expect(gotRun).toEqual({ id: "run-1", status: "completed" });
    expect(eventPage.events).toHaveLength(1);
    expect(eventPage.next_after_seq).toBe(3);

    // A missing thread or run surfaces a typed 404 with its explicit message.
    const missingFetch = vi.fn(async () =>
      jsonResponse({ detail: { error: "not_found", detail: "Thread not found" } }, 404),
    );
    const missing = createClient(
      "tok",
      missingFetch as unknown as typeof fetch,
    );
    await expect(missing.getThread("nope")).rejects.toMatchObject({
      name: "NotFoundError",
      status: 404,
      message: expect.stringMatching(/Thread not found/i),
    });
    await expect(missing.getThread("nope")).rejects.toBeInstanceOf(NotFoundError);
    await expect(missing.getThread("nope")).rejects.toBeInstanceOf(ApiError);

    // 401 on a debug call surfaces UnauthorizedError.
    const unauthorizedFetch = vi.fn(async () =>
      jsonResponse({ detail: { error: "unauthorized" } }, 401),
    );
    const unauthorized = createClient(
      "bad",
      unauthorizedFetch as unknown as typeof fetch,
    );
    await expect(unauthorized.listThreads()).rejects.toBeInstanceOf(
      UnauthorizedError,
    );
  });
});
