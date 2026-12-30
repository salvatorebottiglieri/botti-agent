import { useCallback, useEffect, useRef, useState } from "react";
import type { CortexClient } from "../api/client";
import { ApiError, NotFoundError, UnauthorizedError } from "../api/client";
import type {
  DebugRun,
  DebugThreadDetail,
  DebugThreadMessage,
  DebugThreadSummary,
} from "../api/types";
import { formatDateTime, formatDuration, formatTokens } from "../lib/format";

const RETENTION_NOTICE =
  "Debug events expire after 7 days by default; hidden transcripts after 30 days.";

export interface DebugThreadDetailProps {
  client: CortexClient;
  threadId: string;
  runId?: string;
  showNotice?: boolean;
  onSelectRun?: (threadId: string, runId: string) => void;
  onUnauthorized?: (error: UnauthorizedError) => void;
}

function shortLabel(id: string): string {
  return id.length > 8 ? id.slice(0, 8) : id;
}

function runTimestamp(run: DebugRun): number {
  const raw = run.started_at ?? run.ended_at;
  if (!raw) return 0;
  const parsed = Date.parse(raw);
  return Number.isNaN(parsed) ? 0 : parsed;
}

function sortRunsNewestFirst(runs: DebugRun[]): DebugRun[] {
  return [...runs].sort((first, second) => {
    const diff = runTimestamp(second) - runTimestamp(first);
    if (diff !== 0) return diff;
    return first.id.localeCompare(second.id);
  });
}

function mergeMessages(
  older: DebugThreadMessage[],
  current: DebugThreadMessage[],
): DebugThreadMessage[] {
  const seen = new Set<string>();
  const merged: DebugThreadMessage[] = [];
  for (const message of [...older, ...current]) {
    if (seen.has(message.id)) continue;
    seen.add(message.id);
    merged.push(message);
  }
  return merged;
}

function runHref(threadId: string, runId: string): string {
  return `/console/debug/threads/${encodeURIComponent(
    threadId,
  )}?run=${encodeURIComponent(runId)}`;
}

function LoadingThread() {
  return (
    <div className="skeleton-group" role="status" aria-label="Loading thread">
      <span className="sr-only">Loading thread…</span>
      <div className="skeleton skeleton-60" />
      <div className="skeleton skeleton-80" />
      <div className="skeleton skeleton-40" />
    </div>
  );
}

function SummaryCard({ thread }: { thread: DebugThreadSummary }) {
  return (
    <section
      className="summary-card"
      role="region"
      aria-label="Thread summary"
    >
      <h1>
        <span className={`badge kind-${thread.kind}`}>{thread.kind}</span>{" "}
        {thread.title || shortLabel(thread.id)}
      </h1>
      {thread.summary ? <p className="card-body">{thread.summary}</p> : null}
      <dl className="meta-list">
        <dt>Thread id</dt>
        <dd className="mono">{thread.id}</dd>
        <dt>Conversation id</dt>
        <dd className="mono">{thread.conversation_id}</dd>
        <dt>Kind</dt>
        <dd>{thread.kind}</dd>
        <dt>State</dt>
        <dd>{thread.state}</dd>
        <dt>Messages</dt>
        <dd>{thread.message_count}</dd>
        <dt>Runs</dt>
        <dd>{thread.run_count}</dd>
        <dt>Last activity</dt>
        <dd>
          <time dateTime={thread.last_activity_at}>
            {formatDateTime(thread.last_activity_at)}
          </time>
        </dd>
        <dt>Created</dt>
        <dd>
          <time dateTime={thread.created_at}>
            {formatDateTime(thread.created_at)}
          </time>
        </dd>
      </dl>
    </section>
  );
}

export function DebugThreadDetail({
  client,
  threadId,
  runId,
  showNotice = true,
  onSelectRun,
  onUnauthorized,
}: DebugThreadDetailProps) {
  const [detail, setDetail] = useState<DebugThreadDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [notFound, setNotFound] = useState(false);
  const [unauthorized, setUnauthorized] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unauthorizedRef = useRef(onUnauthorized);
  unauthorizedRef.current = onUnauthorized;
  const requestId = useRef(0);

  const load = useCallback(
    async (before?: string) => {
      const current = requestId.current + 1;
      requestId.current = current;
      if (before) {
        setLoadingOlder(true);
      } else {
        setLoading(true);
        setNotFound(false);
        setUnauthorized(false);
      }
      setError(null);
      try {
        const page = before
          ? await client.getThread(threadId, 50, before)
          : await client.getThread(threadId, 50);
        if (requestId.current !== current) return;
        setDetail((previous) => {
          if (!before || !previous) return page;
          return {
            thread: page.thread ?? previous.thread,
            runs: page.runs?.length ? page.runs : previous.runs,
            messages: mergeMessages(page.messages, previous.messages),
            next_before: page.next_before ?? null,
          };
        });
      } catch (cause) {
        if (requestId.current !== current) return;
        if (cause instanceof UnauthorizedError) {
          setUnauthorized(true);
          unauthorizedRef.current?.(cause);
        } else if (
          cause instanceof NotFoundError ||
          (cause instanceof ApiError && cause.status === 404)
        ) {
          setDetail(null);
          setNotFound(true);
        } else {
          setError("Could not load the thread.");
        }
      } finally {
        if (requestId.current === current) {
          setLoading(false);
          setLoadingOlder(false);
        }
      }
    },
    [client, threadId],
  );

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <LoadingThread />
      </>
    );
  }
  if (notFound) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <div className="banner banner-warn" role="status">
          Thread not found (404).
        </div>
      </>
    );
  }
  if (unauthorized) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <div className="banner banner-warn" role="status">
          Unauthorized (401). Reconnect to continue.
        </div>
      </>
    );
  }
  if (error || !detail) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <div className="banner banner-bad" role="alert">
          <span>{error ?? "Could not load the thread."}</span>
          <button type="button" className="btn" onClick={() => void load()}>
            Retry
          </button>
        </div>
      </>
    );
  }

  const runs = sortRunsNewestFirst(detail.runs);
  const oldestMessageAt = detail.messages.reduce<string | null>((oldest, message) => {
    if (!oldest) return message.created_at;
    return Date.parse(message.created_at) < Date.parse(oldest) ? message.created_at : oldest;
  }, null);
  const nextBefore =
    detail.next_before ?? (detail.messages.length >= 50 ? oldestMessageAt : null);

  return (
    <section className="debug-panel" aria-label="Thread detail">
      {showNotice ? (
        <header className="debug-head">
          <p className="caption">{RETENTION_NOTICE}</p>
        </header>
      ) : null}
      <SummaryCard thread={detail.thread} />

      <h2>Runs</h2>
      {runs.length === 0 ? (
        <p className="muted">No runs recorded for this thread.</p>
      ) : (
        <ul className="run-list" aria-label="Thread runs">
          {runs.map((run) => (
            <li key={run.id} className="run-row">
              <a
                href={runHref(detail.thread.id, run.id)}
                data-run-id={run.id}
                className={`thread-button${
                  runId === run.id ? " selected" : ""
                }`}
                aria-current={runId === run.id ? "true" : undefined}
                onClick={(event) => {
                  event.preventDefault();
                  onSelectRun?.(detail.thread.id, run.id);
                }}
              >
                <span className="badge">{run.kind}</span>
                <span className="mono">{run.id}</span>
                <span className="chip">{run.status}</span>
                <span className="muted mono">
                  {formatDuration(run.latency_ms)} ·{" "}
                  {formatTokens(run.total_tokens)} tokens
                </span>
                {run.stop_reason ? (
                  <span className="muted mono">stop {run.stop_reason}</span>
                ) : null}
                {run.error ? <span className="bad-text">{run.error}</span> : null}
              </a>
            </li>
          ))}
        </ul>
      )}

      <h2>Internal transcript</h2>
      {detail.messages.length === 0 ? (
        <p className="muted">No messages in this thread.</p>
      ) : (
        <ul className="transcript" aria-label="Internal transcript">
          {detail.messages.map((message) => (
            <li
              key={message.id}
              className="transcript-row"
              data-role={message.role}
            >
              <div className="card-head">
                <span className="badge">{message.role}</span>
                {message.run_id ? (
                  <span className="muted mono">
                    run <span className="mono">{message.run_id}</span>
                  </span>
                ) : null}
                <time
                  className="muted mono"
                  dateTime={message.created_at}
                >
                  {formatDateTime(message.created_at)}
                </time>
              </div>
              {message.tool_call_id ? (
                <p className="muted mono">
                  tool_call_id:{" "}
                  <code className="mono">{message.tool_call_id}</code>
                </p>
              ) : null}
              <p className="message-text">{message.content}</p>
              {message.tool_calls && message.tool_calls.length > 0 ? (
                <div className="tool-calls">
                  <span className="caption">tool_calls</span>
                  <pre className="json">
                    {JSON.stringify(message.tool_calls, null, 2)}
                  </pre>
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {nextBefore ? (
        <button
          type="button"
          className="btn"
          disabled={loadingOlder}
          onClick={() => void load(nextBefore)}
        >
          {loadingOlder ? "Loading older…" : "Load older"}
        </button>
      ) : null}
    </section>
  );
}
