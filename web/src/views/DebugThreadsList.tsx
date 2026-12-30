import { useCallback, useEffect, useRef, useState } from "react";
import type { CortexClient } from "../api/client";
import { ApiError, NotFoundError, UnauthorizedError } from "../api/client";
import type {
  DebugThreadParams,
  DebugThreadSummary,
} from "../api/types";
import { formatDateTime } from "../lib/format";

const RETENTION_NOTICE =
  "Debug events expire after 7 days by default; hidden transcripts after 30 days.";

const KINDS = ["main", "topic", "goal", "background", "legacy"] as const;
const STATES = ["created", "active", "idle", "ended"] as const;

export interface DebugThreadsListProps {
  client: CortexClient;
  onSelectThread?: (threadId: string) => void;
  onUnauthorized?: (error: UnauthorizedError) => void;
}

function shortThreadLabel(id: string): string {
  return id.length > 8 ? id.slice(0, 8) : id;
}

function plural(count: number, singular: string): string {
  return `${count} ${count === 1 ? singular : `${singular}s`}`;
}

function LoadingSkeleton() {
  return (
    <div
      className="skeleton-group"
      role="status"
      aria-label="Loading hidden threads"
    >
      <span className="sr-only">Loading hidden threads…</span>
      <div className="skeleton skeleton-80" />
      <div className="skeleton skeleton-60" />
      <div className="skeleton skeleton-40" />
    </div>
  );
}

export function DebugThreadsList({
  client,
  onSelectThread,
  onUnauthorized,
}: DebugThreadsListProps) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  const [state, setState] = useState("");
  const [items, setItems] = useState<DebugThreadSummary[]>([]);
  const [nextBefore, setNextBefore] = useState<string | null>(null);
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
      const params: DebugThreadParams = { limit: 50 };
      const trimmed = query.trim();
      if (trimmed) params.q = trimmed;
      if (kind) params.kind = kind;
      if (state) params.state = state;
      if (before) params.before = before;
      if (before) {
        setLoadingOlder(true);
      } else {
        setLoading(true);
        setNotFound(false);
        setUnauthorized(false);
      }
      setError(null);
      try {
        const page = await client.listThreads(params);
        if (requestId.current !== current) return;
        if (before) {
          setItems((existing) => {
            const known = new Set(existing.map((item) => item.id));
            const older = page.items.filter((item) => !known.has(item.id));
            return [...existing, ...older];
          });
        } else {
          setItems(page.items);
        }
        setNextBefore(page.next_before ?? null);
      } catch (cause) {
        if (requestId.current !== current) return;
        if (cause instanceof UnauthorizedError) {
          setUnauthorized(true);
          unauthorizedRef.current?.(cause);
        } else if (
          cause instanceof NotFoundError ||
          (cause instanceof ApiError && cause.status === 404)
        ) {
          setItems([]);
          setNextBefore(null);
          setNotFound(true);
        } else {
          setItems([]);
          setNextBefore(null);
          setError("Could not load hidden threads.");
        }
      } finally {
        if (requestId.current === current) {
          setLoading(false);
          setLoadingOlder(false);
        }
      }
    },
    [client, kind, query, state],
  );

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="debug-panel" aria-label="Hidden threads">
      <header className="debug-head">
        <h1>Debug threads</h1>
        <p className="caption">{RETENTION_NOTICE}</p>
      </header>

      <div className="debug-filters">
        <label className="caption" htmlFor="debug-search">
          Search
        </label>
        <input
          id="debug-search"
          aria-label="Search threads"
          className="input"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Title, summary or message…"
        />
      </div>

      <div
        className="debug-filters"
        role="group"
        aria-label="Thread kind filter"
      >
        <span className="caption">Kind</span>
        <button
          type="button"
          className={`chip chip-btn${kind === "" ? " chip-accent" : ""}`}
          aria-pressed={kind === ""}
          onClick={() => setKind("")}
        >
          all
        </button>
        {KINDS.map((value) => (
          <button
            key={value}
            type="button"
            className={`chip chip-btn${kind === value ? " chip-accent" : ""}`}
            aria-pressed={kind === value}
            onClick={() => setKind(value)}
          >
            {value}
          </button>
        ))}
      </div>

      <div
        className="debug-filters"
        role="group"
        aria-label="Thread state filter"
      >
        <span className="caption">State</span>
        <button
          type="button"
          className={`chip chip-btn${state === "" ? " chip-accent" : ""}`}
          aria-pressed={state === ""}
          onClick={() => setState("")}
        >
          all
        </button>
        {STATES.map((value) => (
          <button
            key={value}
            type="button"
            className={`chip chip-btn${state === value ? " chip-accent" : ""}`}
            aria-pressed={state === value}
            onClick={() => setState(value)}
          >
            {value}
          </button>
        ))}
      </div>

      {error ? (
        <div className="banner banner-bad" role="alert">
          <span>{error}</span>
          <button type="button" className="btn" onClick={() => void load()}>
            Retry
          </button>
        </div>
      ) : null}

      {notFound ? (
        <div className="banner banner-warn" role="status">
          Threads not found (404).
        </div>
      ) : null}

      {unauthorized ? (
        <div className="banner banner-warn" role="status">
          Unauthorized (401). Reconnect to continue.
        </div>
      ) : null}

      {loading ? <LoadingSkeleton /> : null}

      {!loading && !error && !notFound && !unauthorized && items.length === 0 ? (
        <p className="muted">
          No hidden threads match the current filters. Clear a filter or load
          older.
        </p>
      ) : null}

      <ul className="thread-list" aria-label="Hidden threads">
        {!loading
          ? items.map((thread) => (
              <li
                key={thread.id}
                className="thread-row"
                data-thread-id={thread.id}
                data-kind={thread.kind}
                data-state={thread.state}
              >
                <button
                  type="button"
                  className="thread-button"
                  onClick={() => onSelectThread?.(thread.id)}
                >
                  <span className={`badge kind-${thread.kind}`}>
                    {thread.kind}
                  </span>
                  <span className="thread-title">
                    {thread.title || shortThreadLabel(thread.id)}
                  </span>
                  <span className="chip">{thread.state}</span>
                  <span className="muted mono">
                    {plural(thread.message_count, "message")} ·{" "}
                    {plural(thread.run_count, "run")}
                  </span>
                  <span className="muted mono">
                    {formatDateTime(thread.last_activity_at)}
                  </span>
                  {thread.summary ? (
                    <span className="muted thread-summary">
                      {thread.summary}
                    </span>
                  ) : null}
                </button>
              </li>
            ))
          : null}
      </ul>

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
