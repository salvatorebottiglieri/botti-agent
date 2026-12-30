import { readSseStream } from "./sse";
import type {
  ConversationPage,
  DebugEventPage,
  DebugRun,
  DebugThreadDetail,
  DebugThreadPage,
  DebugThreadParams,
  PendingConsent,
  SseFrame,
} from "./types";

export class UnauthorizedError extends Error {
  constructor(message = "Unauthorized") {
    super(message);
    this.name = "UnauthorizedError";
  }
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export class NotFoundError extends ApiError {
  constructor(message = "Not found (404)") {
    super(404, message);
    this.name = "NotFoundError";
  }
}

export interface CortexClient {
  getConversation(limit?: number, before?: string): Promise<ConversationPage>;
  getPendingConsent(): Promise<PendingConsent | null>;
  streamChat(
    message: string,
    onFrame: (frame: SseFrame) => void,
  ): Promise<void>;
  resumeStream(
    turnId: string,
    after: number,
    onFrame: (frame: SseFrame) => void,
  ): Promise<void>;
  listThreads(params?: DebugThreadParams): Promise<DebugThreadPage>;
  getThread(
    threadId: string,
    limit?: number,
    before?: string,
  ): Promise<DebugThreadDetail>;
  getRun(runId: string): Promise<DebugRun>;
  listRunEvents(
    runId: string,
    afterSeq?: number,
    limit?: number,
  ): Promise<DebugEventPage>;
}

function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

async function failureMessage(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object") {
      const detail = (body as Record<string, unknown>).detail;
      if (typeof detail === "string") return detail;
      if (detail && typeof detail === "object") {
        const nested = (detail as Record<string, unknown>).detail;
        if (typeof nested === "string") return nested;
      }
    }
  } catch {
    // Fall through to the status text.
  }
  return response.statusText || `HTTP ${response.status}`;
}

export function createClient(
  token: string,
  fetchImpl: typeof fetch = globalThis.fetch.bind(globalThis),
): CortexClient {
  function headers(extra: Record<string, string> = {}): Record<string, string> {
    return { ...extra, Authorization: `Bearer ${token}` };
  }

  async function request<T>(
    path: string,
    init: RequestInit = {},
  ): Promise<T> {
    const response = await fetchImpl(path, {
      ...init,
      headers: headers({
        Accept: "application/json",
        ...((init.headers as Record<string, string> | undefined) ?? {}),
      }),
    });
    if (response.status === 401) throw new UnauthorizedError();
    if (response.status === 404) {
      const detail = await failureMessage(response);
      throw new NotFoundError(`Not found (404): ${detail}`);
    }
    if (!response.ok) {
      throw new ApiError(response.status, await failureMessage(response));
    }
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async function requestSse(
    path: string,
    init: RequestInit,
    onFrame: (frame: SseFrame) => void,
  ): Promise<void> {
    const response = await fetchImpl(path, {
      ...init,
      headers: headers({
        Accept: "text/event-stream",
        ...((init.headers as Record<string, string> | undefined) ?? {}),
      }),
    });
    if (response.status === 401) throw new UnauthorizedError();
    if (response.status === 404) {
      const detail = await failureMessage(response);
      throw new NotFoundError(`Not found (404): ${detail}`);
    }
    if (!response.ok) {
      throw new ApiError(response.status, await failureMessage(response));
    }
    if (!response.body) return;
    await readSseStream(response.body, onFrame);
  }

  return {
    getConversation(limit = 50, before) {
      return request<ConversationPage>(
        `/conversation${query({ limit, before })}`,
      );
    },

    async getPendingConsent() {
      try {
        return await request<PendingConsent>("/conversation/pending-consent");
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },

    streamChat(message, onFrame) {
      return requestSse(
        "/chat/stream",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message }),
        },
        onFrame,
      );
    },

    resumeStream(turnId, after, onFrame) {
      const search = new URLSearchParams({
        turn_id: turnId,
        after: String(after),
      }).toString();
      return requestSse(
        `/chat/stream/resume?${search}`,
        { method: "GET" },
        (frame) => {
          if (frame.id <= after) return;
          onFrame(frame);
        },
      );
    },

    listThreads(params = {}) {
      return request<DebugThreadPage>(
        `/debug/threads${query({
          q: params.q,
          kind: params.kind,
          state: params.state,
          limit: params.limit,
          before: params.before,
        })}`,
        { method: "GET" },
      );
    },

    getThread(threadId, limit, before) {
      return request<DebugThreadDetail>(
        `/debug/threads/${encodeURIComponent(threadId)}${query({ limit, before })}`,
        { method: "GET" },
      );
    },

    async getRun(runId) {
      const body = await request<{ run: DebugRun }>(
        `/debug/runs/${encodeURIComponent(runId)}`,
        { method: "GET" },
      );
      return body.run;
    },

    listRunEvents(runId, afterSeq = 0, limit) {
      return request<DebugEventPage>(
        `/debug/runs/${encodeURIComponent(runId)}/events${query({
          after_seq: afterSeq,
          limit,
        })}`,
        { method: "GET" },
      );
    },
  };
}
