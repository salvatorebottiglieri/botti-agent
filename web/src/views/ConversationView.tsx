import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { ApiError, UnauthorizedError, type CortexClient } from "../api/client";
import type {
  Conversation,
  ConversationMessage,
  ConversationTurn,
  SseFrame,
} from "../api/types";
import { formatTime, shortId } from "../lib/format";
import {
  answerAskUser,
  answerConsent,
  applyFrame,
  emptyTurn,
  pendingConsentTurn,
  resumeCursor,
  type ErrorPart as ErrorPartState,
  type TurnState,
} from "../state/turn";
import { TurnView } from "./TurnView";

interface ConversationViewProps {
  client: CortexClient;
  onUnauthorized?: (error: UnauthorizedError) => void;
  onStatusChange?: (status: string) => void;
}

interface TurnGroup {
  key: string;
  threadId: string;
  runId: string | null;
  threadKind: string;
  startedAt: string;
  messages: ConversationMessage[];
}

interface LiveTurn {
  localId: string;
  userMessage: string;
  turn: TurnState;
}

export function groupTurns(turns: ConversationTurn[]): TurnGroup[] {
  const groups: TurnGroup[] = [];
  const byKey = new Map<string, TurnGroup>();
  for (const turn of turns) {
    const key = `${turn.thread_id}:${turn.run_id ?? "none"}`;
    const existing = byKey.get(key);
    if (existing) {
      existing.messages = [...existing.messages, ...turn.messages];
      if (Date.parse(turn.started_at) < Date.parse(existing.startedAt)) {
        existing.startedAt = turn.started_at;
      }
      continue;
    }
    const group: TurnGroup = {
      key,
      threadId: turn.thread_id,
      runId: turn.run_id,
      threadKind: turn.thread_kind,
      startedAt: turn.started_at,
      messages: [...turn.messages],
    };
    byKey.set(key, group);
    groups.push(group);
  }
  return groups.sort(
    (first, second) => Date.parse(first.startedAt) - Date.parse(second.startedAt),
  );
}

function turnKey(turn: ConversationTurn): string {
  return `${turn.thread_id}|${turn.run_id ?? ""}|${turn.started_at}`;
}

export function agentStatusForTurn(turn: TurnState | null): string {
  if (!turn || turn.status === "idle") return "ready";
  if (turn.status === "error") return "error";
  if (turn.status === "complete") return "ready";
  if (turn.status === "disconnected") return "disconnected";
  const pendingTool = [...turn.parts]
    .reverse()
    .find((part) => part.kind === "tool" && part.status === "running");
  if (pendingTool) return "running tool";
  const pendingConsent = [...turn.parts]
    .reverse()
    .find((part) => part.kind === "consent" && part.answeredLabel === null);
  if (pendingConsent) return "waiting consent";
  const pendingAsk = [...turn.parts]
    .reverse()
    .find((part) => part.kind === "ask_user" && !part.answered);
  if (pendingAsk) return "waiting answer";
  const last = turn.parts[turn.parts.length - 1];
  if (last && last.kind === "text" && last.streaming) return "answer";
  return "thinking";
}

function failureMessage(error: unknown): string {
  if (error instanceof Error && error.message.length > 0) return error.message;
  return "The request failed.";
}

function failureCode(error: unknown): string | null {
  if (error instanceof ApiError) return `http_${error.status}`;
  return null;
}

function hasUnansweredConsent(turn: TurnState | null): boolean {
  if (!turn) return false;
  return turn.parts.some(
    (part) => part.kind === "consent" && part.answeredLabel === null,
  );
}

export function ConversationView({
  client,
  onUnauthorized,
  onStatusChange,
}: ConversationViewProps) {
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [turns, setTurns] = useState<ConversationTurn[]>([]);
  const [nextBefore, setNextBefore] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [olderError, setOlderError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [liveTurns, setLiveTurns] = useState<LiveTurn[]>([]);
  const [pendingConsent, setPendingConsent] = useState<TurnState | null>(null);

  const unauthorizedRef = useRef(onUnauthorized);
  unauthorizedRef.current = onUnauthorized;
  const statusRef = useRef(onStatusChange);
  statusRef.current = onStatusChange;

  const liveTurnsRef = useRef<LiveTurn[]>([]);
  const pendingConsentRef = useRef<TurnState | null>(null);
  const activeLocalIdRef = useRef<string | null>(null);
  const nextLocalIdRef = useRef(0);
  const settledRef = useRef<Set<string>>(new Set());

  const scrollRef = useRef<HTMLDivElement>(null);
  const pendingScroll = useRef<number | null>(null);

  const publishStatus = useCallback(() => {
    const activeId = activeLocalIdRef.current;
    const active = activeId
      ? liveTurnsRef.current.find((item) => item.localId === activeId)?.turn
      : undefined;
    let label = agentStatusForTurn(active ?? null);
    if (
      hasUnansweredConsent(pendingConsentRef.current) &&
      (label === "ready" || label === "thinking")
    ) {
      label = "waiting consent";
    }
    statusRef.current?.(label);
  }, []);

  const commitLiveTurns = useCallback((next: LiveTurn[]) => {
    liveTurnsRef.current = next;
    setLiveTurns(next);
  }, []);

  const updateLiveTurn = useCallback(
    (localId: string, update: (turn: TurnState) => TurnState) => {
      const next = liveTurnsRef.current.map((item) =>
        item.localId === localId ? { ...item, turn: update(item.turn) } : item,
      );
      commitLiveTurns(next);
    },
    [commitLiveTurns],
  );

  const loadInitial = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const page = await client.getConversation(50);
      setConversation(page.conversation);
      setTurns(page.turns);
      setNextBefore(page.next_before ?? null);
      setLoaded(true);
      publishStatus();
    } catch (cause) {
      if (cause instanceof UnauthorizedError) {
        unauthorizedRef.current?.(cause);
      } else {
        setError("Could not load the conversation. The loaded state is kept.");
        statusRef.current?.("error");
      }
    } finally {
      setLoading(false);
    }
  }, [client, publishStatus]);

  const loadPendingConsent = useCallback(async () => {
    try {
      const pending = await client.getPendingConsent();
      const current = pendingConsentRef.current;
      if (!pending) {
        if (current) {
          pendingConsentRef.current = null;
          setPendingConsent(null);
          publishStatus();
        }
        return;
      }
      const next = pendingConsentTurn(pending);
      if (current) {
        const existing = current.parts.find((part) => part.kind === "consent");
        const incoming = next.parts.find((part) => part.kind === "consent");
        if (
          existing &&
          incoming &&
          existing.id === incoming.id &&
          existing.kind === "consent" &&
          existing.answeredLabel !== null
        ) {
          return;
        }
      }
      pendingConsentRef.current = next;
      setPendingConsent(next);
      publishStatus();
    } catch (cause) {
      if (cause instanceof UnauthorizedError) {
        unauthorizedRef.current?.(cause);
      }
    }
  }, [client, publishStatus]);

  useEffect(() => {
    void loadInitial();
    void loadPendingConsent();
  }, [loadInitial, loadPendingConsent]);

  useLayoutEffect(() => {
    const element = scrollRef.current;
    if (element && pendingScroll.current !== null) {
      const distanceFromBottom = pendingScroll.current;
      pendingScroll.current = null;
      element.scrollTop = element.scrollHeight - distanceFromBottom;
    }
  }, [turns, liveTurns, pendingConsent]);

  const loadOlder = useCallback(async () => {
    if (!nextBefore || loadingOlder) return;
    setLoadingOlder(true);
    setOlderError(null);
    const element = scrollRef.current;
    if (element) {
      pendingScroll.current = element.scrollHeight - element.scrollTop;
    }
    try {
      const page = await client.getConversation(50, nextBefore);
      setTurns((current) => {
        const known = new Set(current.map(turnKey));
        const older = page.turns.filter((turn) => !known.has(turnKey(turn)));
        return [...older, ...current];
      });
      setNextBefore(page.next_before ?? null);
    } catch (cause) {
      if (cause instanceof UnauthorizedError) {
        unauthorizedRef.current?.(cause);
      } else {
        setOlderError("Could not load older turns.");
      }
    } finally {
      setLoadingOlder(false);
    }
  }, [client, loadingOlder, nextBefore]);

  const refreshConversation = useCallback(async () => {
    try {
      const page = await client.getConversation(50);
      setConversation(page.conversation);
      setTurns(page.turns);
      setNextBefore(page.next_before ?? null);
      setLoaded(true);
    } catch (cause) {
      if (cause instanceof UnauthorizedError) {
        unauthorizedRef.current?.(cause);
      }
    }
  }, [client]);

  const handleSettled = useCallback(
    (localId: string) => {
      if (settledRef.current.has(localId)) return;
      settledRef.current.add(localId);
      void refreshConversation();
      void loadPendingConsent();
      publishStatus();
    },
    [loadPendingConsent, publishStatus, refreshConversation],
  );

  const sendMessage = useCallback(
    async (message: string) => {
      if (message.length === 0) return;
      nextLocalIdRef.current += 1;
      const localId = `live-${nextLocalIdRef.current}`;
      const initial: LiveTurn = {
        localId,
        userMessage: message,
        turn: { ...emptyTurn(), status: "streaming" },
      };
      commitLiveTurns([...liveTurnsRef.current, initial]);
      activeLocalIdRef.current = localId;
      publishStatus();
      try {
        await client.streamChat(message, (frame: SseFrame) => {
          const current = liveTurnsRef.current.find(
            (item) => item.localId === localId,
          );
          if (!current) return;
          const next = applyFrame(current.turn, frame);
          updateLiveTurn(localId, () => next);
          publishStatus();
          if (frame.event === "done" || frame.event === "error") {
            handleSettled(localId);
          }
        });
      } catch (cause) {
        if (cause instanceof UnauthorizedError) {
          unauthorizedRef.current?.(cause);
          return;
        }
        const current = liveTurnsRef.current.find(
          (item) => item.localId === localId,
        )?.turn;
        if (!current) return;
        if (current.turnId || current.parts.length > 0) {
          const cut: TurnState = { ...current, status: "disconnected" };
          updateLiveTurn(localId, () => cut);
          publishStatus();
        } else {
          const part: ErrorPartState = {
            id: `error:${current.parts.length}`,
            kind: "error",
            message: failureMessage(cause),
            code: failureCode(cause),
            retryable: true,
          };
          const failed: TurnState = {
            ...current,
            status: "error",
            parts: [...current.parts, part],
          };
          updateLiveTurn(localId, () => failed);
          publishStatus();
        }
        return;
      }
      const final = liveTurnsRef.current.find(
        (item) => item.localId === localId,
      )?.turn;
      if (final && (final.status === "streaming" || final.status === "resuming")) {
        const cut: TurnState = { ...final, status: "disconnected" };
        updateLiveTurn(localId, () => cut);
        publishStatus();
      }
    },
    [client, commitLiveTurns, handleSettled, publishStatus, updateLiveTurn],
  );

  const handleReconnect = useCallback(
    async (localId: string) => {
      const item = liveTurnsRef.current.find(
        (entry) => entry.localId === localId,
      );
      if (!item) return;
      const cursor = resumeCursor(item.turn);
      if (!cursor) return;
      const resuming: TurnState = { ...item.turn, status: "resuming" };
      updateLiveTurn(localId, () => resuming);
      publishStatus();
      try {
        await client.resumeStream(cursor.turnId, cursor.after, (frame: SseFrame) => {
          if (frame.id <= cursor.after) return;
          const current = liveTurnsRef.current.find(
            (entry) => entry.localId === localId,
          );
          if (!current) return;
          const next = applyFrame(current.turn, frame);
          updateLiveTurn(localId, () => next);
          publishStatus();
          if (frame.event === "done" || frame.event === "error") {
            handleSettled(localId);
          }
        });
      } catch (cause) {
        if (cause instanceof UnauthorizedError) {
          unauthorizedRef.current?.(cause);
          return;
        }
        const current = liveTurnsRef.current.find(
          (entry) => entry.localId === localId,
        )?.turn;
        if (!current) return;
        if (cause instanceof ApiError && cause.status === 404) {
          const part: ErrorPartState = {
            id: `error:${current.parts.length}`,
            kind: "error",
            message: "This turn can no longer be resumed.",
            code: "no_resumable_turn",
            retryable: true,
          };
          const failed: TurnState = {
            ...current,
            status: "error",
            parts: [...current.parts, part],
          };
          updateLiveTurn(localId, () => failed);
          publishStatus();
        } else {
          const cut: TurnState = { ...current, status: "disconnected" };
          updateLiveTurn(localId, () => cut);
          publishStatus();
        }
        return;
      }
      const final = liveTurnsRef.current.find(
        (entry) => entry.localId === localId,
      )?.turn;
      if (final && (final.status === "resuming" || final.status === "streaming")) {
        const cut: TurnState = { ...final, status: "disconnected" };
        updateLiveTurn(localId, () => cut);
        publishStatus();
      }
    },
    [client, handleSettled, publishStatus, updateLiveTurn],
  );

  const retryTurn = useCallback(
    (localId: string) => {
      const item = liveTurnsRef.current.find(
        (entry) => entry.localId === localId,
      );
      if (!item) return;
      void sendMessage(item.userMessage);
    },
    [sendMessage],
  );

  const handleConsentAnswer = useCallback(
    (localId: string | null, partId: string, label: string) => {
      if (localId === null) {
        const current = pendingConsentRef.current;
        if (!current) return;
        const updated = answerConsent(current, partId, label);
        if (updated === current) return;
        pendingConsentRef.current = updated;
        setPendingConsent(updated);
        publishStatus();
        void sendMessage(label);
        return;
      }
      const item = liveTurnsRef.current.find(
        (entry) => entry.localId === localId,
      );
      if (!item) return;
      const updated = answerConsent(item.turn, partId, label);
      if (updated === item.turn) return;
      updateLiveTurn(localId, () => updated);
      publishStatus();
      void sendMessage(label);
    },
    [publishStatus, sendMessage, updateLiveTurn],
  );

  const handleAskAnswer = useCallback(
    (localId: string, partId: string, answer: string) => {
      const item = liveTurnsRef.current.find(
        (entry) => entry.localId === localId,
      );
      if (!item) return;
      const updated = answerAskUser(item.turn, partId, answer);
      if (updated === item.turn) return;
      updateLiveTurn(localId, () => updated);
      publishStatus();
      void sendMessage(answer);
    },
    [publishStatus, sendMessage, updateLiveTurn],
  );

  const submitDraft = useCallback(() => {
    const message = draft.trim();
    if (message.length === 0) return;
    setDraft("");
    const activeId = activeLocalIdRef.current;
    if (activeId) {
      const item = liveTurnsRef.current.find(
        (entry) => entry.localId === activeId,
      );
      const pendingAsk = item
        ? [...item.turn.parts]
            .reverse()
            .find((part) => part.kind === "ask_user" && !part.answered)
        : undefined;
      if (item && pendingAsk && pendingAsk.kind === "ask_user") {
        updateLiveTurn(activeId, (turn) =>
          answerAskUser(turn, pendingAsk.id, message),
        );
        publishStatus();
      }
    }
    void sendMessage(message);
  }, [draft, publishStatus, sendMessage, updateLiveTurn]);

  const handleComposerKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      submitDraft();
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    submitDraft();
  };

  const handleScroll = () => {
    const element = scrollRef.current;
    if (
      element &&
      element.scrollTop < 80 &&
      nextBefore &&
      !loadingOlder &&
      !olderError
    ) {
      void loadOlder();
    }
  };

  const groups = groupTurns(turns);
  const suppressed = new Set<string>();
  for (const item of liveTurns) {
    if (item.turn.threadId && item.turn.runId) {
      suppressed.add(`${item.turn.threadId}:${item.turn.runId}`);
    }
  }
  const visibleGroups = groups.filter(
    (group) => !suppressed.has(`${group.threadId}:${group.runId ?? "none"}`),
  );
  const showTurnList =
    loaded &&
    (visibleGroups.length > 0 || liveTurns.length > 0 || pendingConsent !== null);
  const showEmpty =
    loaded && !error && turns.length === 0 && liveTurns.length === 0 && !pendingConsent;

  return (
    <div className="chat-view">
      <div
        className="chat-scroll"
        ref={scrollRef}
        onScroll={handleScroll}
        data-testid="conversation-scroll"
      >
        <div className="reading">
          {loading && !loaded ? (
            <div
              className="skeleton-group"
              role="status"
              aria-label="Loading conversation"
              data-testid="conversation-loading"
            >
              <div className="skeleton skeleton-40" />
              <div className="skeleton skeleton-80" />
              <div className="skeleton skeleton-60" />
              <div className="skeleton skeleton-40" />
              <div className="skeleton skeleton-80" />
              <div className="skeleton skeleton-60" />
            </div>
          ) : null}

          {error ? (
            <div className="banner banner-bad" role="alert">
              <span>{error}</span>
              <button
                type="button"
                className="btn"
                onClick={() => void loadInitial()}
              >
                Retry
              </button>
            </div>
          ) : null}

          {showEmpty ? (
            <div className="empty-state">
              <div className="mascot-ring" aria-hidden="true">
                C
              </div>
              <h1>One conversation, always yours</h1>
              <p>
                Type below to start. Cortex keeps its work in hidden threads you
                can inspect from Debug.
              </p>
            </div>
          ) : null}

          {showTurnList ? (
            <div className="turn-list">
              {nextBefore ? (
                <div className="load-older">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void loadOlder()}
                    disabled={loadingOlder}
                  >
                    {loadingOlder ? "Loading older…" : "Load older"}
                  </button>
                  {olderError ? (
                    <div className="banner banner-bad" role="alert">
                      <span>{olderError}</span>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => void loadOlder()}
                      >
                        Retry
                      </button>
                    </div>
                  ) : null}
                </div>
              ) : null}
              {visibleGroups.map((group) => (
                <article
                  key={group.key}
                  className="turn-group"
                  data-thread-kind={group.threadKind}
                  data-run-id={group.runId ?? ""}
                >
                  <header className="part-meta">
                    <span
                      className={`badge kind-${group.threadKind}`}
                      aria-label={`Provenance: ${group.threadKind}`}
                    >
                      {group.threadKind}
                    </span>
                    <time dateTime={group.startedAt}>
                      {formatTime(group.startedAt)}
                    </time>
                    {group.runId ? (
                      <span className="mono muted">run {shortId(group.runId)}</span>
                    ) : null}
                  </header>
                  {group.messages.map((message) => (
                    <div
                      key={message.id}
                      className={`row ${message.role === "user" ? "row-user" : "row-assistant"}`}
                    >
                      <div
                        className={`bubble ${message.role === "user" ? "bubble-user" : "bubble-assistant"}`}
                      >
                        <p className="message-text">{message.content}</p>
                      </div>
                    </div>
                  ))}
                </article>
              ))}
              {pendingConsent ? (
                <article
                  className="turn-group pending-consent"
                  data-testid="pending-consent"
                >
                  <header className="part-meta">
                    <span className="badge">consent</span>
                    <span className="muted">pending</span>
                  </header>
                  <TurnView
                    turn={pendingConsent}
                    onAnswerConsent={(partId, label) =>
                      handleConsentAnswer(null, partId, label)
                    }
                  />
                </article>
              ) : null}
              {liveTurns.map((item) => (
                <article
                  key={item.localId}
                  className="turn-group live-turn"
                  data-live-turn={item.localId}
                  data-run-id={item.turn.runId ?? ""}
                >
                  <header className="part-meta">
                    <span className="badge">live</span>
                    {item.turn.runId ? (
                      <span className="mono muted">
                        run {shortId(item.turn.runId)}
                      </span>
                    ) : null}
                  </header>
                  {item.userMessage ? (
                    <div className="row row-user">
                      <div className="bubble bubble-user">
                        <p className="message-text">{item.userMessage}</p>
                      </div>
                    </div>
                  ) : null}
                  <TurnView
                    turn={item.turn}
                    onAnswerConsent={(partId, label) =>
                      handleConsentAnswer(item.localId, partId, label)
                    }
                    onAnswerAsk={(partId, answer) =>
                      handleAskAnswer(item.localId, partId, answer)
                    }
                    onRetry={() => retryTurn(item.localId)}
                  />
                  {item.turn.status === "disconnected" ? (
                    <div
                      className="banner banner-warn"
                      role="status"
                      data-testid="reconnect-banner"
                    >
                      <span>Connection lost. Reconnect to resume the same turn.</span>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => void handleReconnect(item.localId)}
                      >
                        Reconnect
                      </button>
                    </div>
                  ) : null}
                  {item.turn.status === "resuming" ? (
                    <div className="banner banner-warn" role="status">
                      Resuming…
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          ) : null}
          {conversation ? (
            <span className="sr-only" data-testid="conversation-title">
              {conversation.title}
            </span>
          ) : null}
        </div>
      </div>
      <form className="composer" onSubmit={handleSubmit}>
        <label htmlFor="composer-input" className="sr-only">
          Message
        </label>
        <textarea
          id="composer-input"
          className="composer-input"
          rows={2}
          value={draft}
          placeholder="Write a message…"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={handleComposerKey}
        />
        <button type="submit" className="btn btn-primary">
          Send
        </button>
      </form>
    </div>
  );
}
