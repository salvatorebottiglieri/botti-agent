import { useCallback, useEffect, useRef, useState } from "react";
import type { CortexClient } from "../api/client";
import { ApiError, NotFoundError, UnauthorizedError } from "../api/client";
import type { DebugEvent, DebugRun } from "../api/types";
import { formatDuration, formatTokens } from "../lib/format";
import { EVENT_TYPES, EventTimeline } from "./EventTimeline";

const RETENTION_NOTICE =
  "Debug events expire after 7 days by default; hidden transcripts after 30 days.";

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

export interface DebugRunDetailProps {
  client: CortexClient;
  runId: string;
  pollIntervalMs?: number;
  showNotice?: boolean;
  onUnauthorized?: (error: UnauthorizedError) => void;
}

function isTerminalStatus(value: unknown): value is string {
  return typeof value === "string" && TERMINAL_STATUSES.has(value);
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function payloadSearchText(payload: Record<string, unknown>): string {
  try {
    return JSON.stringify(payload ?? {});
  } catch {
    return "";
  }
}

function mergeEvents(current: DebugEvent[], incoming: DebugEvent[]): DebugEvent[] {
  if (incoming.length === 0) return current;
  const known = new Set(current.map((event) => `${event.id}:${event.seq}`));
  const additions = incoming.filter(
    (event) => !known.has(`${event.id}:${event.seq}`),
  );
  if (additions.length === 0) return current;
  return [...current, ...additions].sort((first, second) => first.seq - second.seq);
}

function latestSeq(events: DebugEvent[], fallback: number): number {
  return events.reduce(
    (maximum, event) => (event.seq > maximum ? event.seq : maximum),
    fallback,
  );
}

function applyFinished(
  previous: DebugRun | null,
  payload: Record<string, unknown>,
  fallbackStatus: string,
): DebugRun | null {
  if (!previous) return previous;
  const usage = asRecord(payload.usage);
  const status = isTerminalStatus(payload.status)
    ? payload.status
    : fallbackStatus;
  const numberOr = (value: unknown, current: number): number =>
    typeof value === "number" && Number.isFinite(value) ? value : current;
  return {
    ...previous,
    status,
    stop_reason:
      typeof payload.stop_reason === "string"
        ? payload.stop_reason
        : previous.stop_reason,
    latency_ms:
      typeof payload.latency_ms === "number"
        ? payload.latency_ms
        : previous.latency_ms,
    prompt_tokens: numberOr(
      usage.prompt_tokens ?? payload.prompt_tokens,
      previous.prompt_tokens,
    ),
    completion_tokens: numberOr(
      usage.completion_tokens ?? payload.completion_tokens,
      previous.completion_tokens,
    ),
    total_tokens: numberOr(
      usage.total_tokens ?? payload.total_tokens,
      previous.total_tokens,
    ),
    error:
      typeof payload.error === "string" ? payload.error : previous.error,
  };
}

function LoadingRun() {
  return (
    <div className="skeleton-group" role="status" aria-label="Loading run">
      <span className="sr-only">Loading run…</span>
      <div className="skeleton skeleton-40" />
      <div className="skeleton skeleton-80" />
      <div className="skeleton skeleton-60" />
    </div>
  );
}

export function DebugRunDetail({
  client,
  runId,
  pollIntervalMs = 2000,
  showNotice = true,
  onUnauthorized,
}: DebugRunDetailProps) {
  const [run, setRun] = useState<DebugRun | null>(null);
  const [events, setEvents] = useState<DebugEvent[]>([]);
  const [nextAfterSeq, setNextAfterSeq] = useState(0);
  const nextAfterRef = useRef(0);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [unauthorized, setUnauthorized] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [eventTypeFilter, setEventTypeFilter] = useState("");
  const [textFilter, setTextFilter] = useState("");
  const unauthorizedRef = useRef(onUnauthorized);
  unauthorizedRef.current = onUnauthorized;
  const requestId = useRef(0);
  const runStatus = run?.status;

  const load = useCallback(async () => {
    const current = requestId.current + 1;
    requestId.current = current;
    setLoading(true);
    setNotFound(false);
    setUnauthorized(false);
    setError(null);
    try {
      const [loadedRun, page] = await Promise.all([
        client.getRun(runId),
        client.listRunEvents(runId, 0, 500),
      ]);
      if (requestId.current !== current) return;
      const loadedEvents = [...(page.events ?? [])].sort(
        (first, second) => first.seq - second.seq,
      );
      const finished = loadedEvents.find(
        (event) => event.event_type === "run_finished",
      );
      let effectiveRun = loadedRun;
      if (finished) {
        const finishedPayload = asRecord(finished.payload);
        const status = isTerminalStatus(finishedPayload.status)
          ? finishedPayload.status
          : "completed";
        if (loadedRun.status === "running" || !isTerminalStatus(loadedRun.status)) {
          effectiveRun =
            applyFinished(loadedRun, finishedPayload, status) ?? loadedRun;
        }
      }
      setRun(effectiveRun);
      setEvents(loadedEvents);
      const next =
        page.next_after_seq ?? latestSeq(loadedEvents, 0);
      nextAfterRef.current = next;
      setNextAfterSeq(next);
    } catch (cause) {
      if (requestId.current !== current) return;
      if (cause instanceof UnauthorizedError) {
        setUnauthorized(true);
        unauthorizedRef.current?.(cause);
      } else if (
        cause instanceof NotFoundError ||
        (cause instanceof ApiError && cause.status === 404)
      ) {
        setRun(null);
        setEvents([]);
        setNotFound(true);
      } else {
        setError("Could not load the run.");
      }
    } finally {
      if (requestId.current === current) setLoading(false);
    }
  }, [client, runId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!run || run.status !== "running") return;
    let cancelled = false;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const isVisible = () =>
      typeof document === "undefined" ||
      document.visibilityState === "visible";

    const schedule = () => {
      if (cancelled || stopped) return;
      timer = setTimeout(() => {
        void tick();
      }, pollIntervalMs);
    };

    const tick = async () => {
      timer = undefined;
      if (cancelled || stopped) return;
      if (!isVisible()) {
        schedule();
        return;
      }
      try {
        const page = await client.listRunEvents(
          runId,
          nextAfterRef.current,
          500,
        );
        if (cancelled || stopped) return;
        const incoming = [...(page.events ?? [])].sort(
          (first, second) => first.seq - second.seq,
        );
        if (incoming.length > 0) {
          setEvents((current) => mergeEvents(current, incoming));
          const next =
            page.next_after_seq ??
            latestSeq(incoming, nextAfterRef.current);
          nextAfterRef.current = next;
          setNextAfterSeq(next);
          const finished = incoming.find(
            (event) =>
              event.event_type === "run_finished" ||
              isTerminalStatus(asRecord(event.payload).status),
          );
          if (finished) {
            const payload = asRecord(finished.payload);
            const fallback = isTerminalStatus(payload.status)
              ? payload.status
              : "completed";
            stopped = true;
            setRun((previous) => applyFinished(previous, payload, fallback));
            return;
          }
        } else if (
          page.next_after_seq !== null &&
          page.next_after_seq !== undefined
        ) {
          nextAfterRef.current = page.next_after_seq;
          setNextAfterSeq(page.next_after_seq);
        }
      } catch (cause) {
        if (cancelled) return;
        if (cause instanceof UnauthorizedError) {
          unauthorizedRef.current?.(cause);
          stopped = true;
          return;
        }
        if (
          cause instanceof NotFoundError ||
          (cause instanceof ApiError && cause.status === 404)
        ) {
          setRun(null);
          setEvents([]);
          setNotFound(true);
          stopped = true;
          return;
        }
        schedule();
        return;
      }
      schedule();
    };

    const onVisibility = () => {
      if (cancelled || stopped || !isVisible()) return;
      if (timer) clearTimeout(timer);
      timer = undefined;
      void tick();
    };

    document.addEventListener("visibilitychange", onVisibility);
    schedule();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [client, pollIntervalMs, runId, runStatus]);

  if (loading) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <LoadingRun />
      </>
    );
  }
  if (notFound) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <div className="banner banner-warn" role="status">
          Run not found (404).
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
  if (error || !run) {
    return (
      <>
        {showNotice ? <p className="caption">{RETENTION_NOTICE}</p> : null}
        <div className="banner banner-bad" role="alert">
          <span>{error ?? "Could not load the run."}</span>
          <button type="button" className="btn" onClick={() => void load()}>
            Retry
          </button>
        </div>
      </>
    );
  }

  const needle = textFilter.trim().toLowerCase();
  const filtered = events.filter((event) => {
    if (eventTypeFilter && event.event_type !== eventTypeFilter) return false;
    if (!needle) return true;
    const haystack = `${event.event_type} ${payloadSearchText(
      event.payload,
    )}`.toLowerCase();
    return haystack.includes(needle);
  });

  return (
    <section className="debug-panel run-detail" aria-label="Run detail">
      {showNotice ? (
        <header className="debug-head">
          <p className="caption">{RETENTION_NOTICE}</p>
        </header>
      ) : null}

      <section className="summary-card" role="region" aria-label="Run summary">
        <h2>
          Run <span className="mono">{run.id}</span>
        </h2>
        <dl className="meta-list">
          <dt>Status</dt>
          <dd>{run.status}</dd>
          <dt>Stop reason</dt>
          <dd>{run.stop_reason ?? "—"}</dd>
          <dt>Kind</dt>
          <dd>{run.kind}</dd>
          <dt>Latency</dt>
          <dd>
            {formatDuration(run.latency_ms)}
            {run.latency_ms !== null ? ` (${run.latency_ms} ms)` : ""}
          </dd>
          <dt>Prompt tokens</dt>
          <dd>{formatTokens(run.prompt_tokens)}</dd>
          <dt>Completion tokens</dt>
          <dd>{formatTokens(run.completion_tokens)}</dd>
          <dt>Total tokens</dt>
          <dd>{formatTokens(run.total_tokens)}</dd>
          <dt>Goal id</dt>
          <dd className="mono">{run.goal_id ?? "—"}</dd>
          <dt>Error</dt>
          <dd className="bad-text">{run.error ?? "—"}</dd>
        </dl>
      </section>

      <div className="debug-filters">
        <label className="caption" htmlFor="event-text-filter">
          Text filter
        </label>
        <input
          id="event-text-filter"
          aria-label="Filter events"
          className="input"
          value={textFilter}
          onChange={(event) => setTextFilter(event.target.value)}
          placeholder="Event type or payload text…"
        />
      </div>

      <div
        className="debug-filters"
        role="group"
        aria-label="Event type filter"
      >
        <span className="caption">Event type</span>
        <button
          type="button"
          className={`chip chip-btn${
            eventTypeFilter === "" ? " chip-accent" : ""
          }`}
          aria-pressed={eventTypeFilter === ""}
          onClick={() => setEventTypeFilter("")}
        >
          all
        </button>
        {EVENT_TYPES.map((type) => (
          <button
            key={type}
            type="button"
            className={`chip chip-btn${
              eventTypeFilter === type ? " chip-accent" : ""
            }`}
            aria-pressed={eventTypeFilter === type}
            onClick={() => setEventTypeFilter(type)}
          >
            {type}
          </button>
        ))}
      </div>

      <p className="muted caption">
        {filtered.length} of {events.length} events · next after_seq{" "}
        {nextAfterSeq}
      </p>

      <EventTimeline events={filtered} />
    </section>
  );
}
