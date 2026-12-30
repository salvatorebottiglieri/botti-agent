import { useEffect, useState } from "react";
import type { CortexClient } from "../api/client";
import type { UnauthorizedError } from "../api/client";
import { DebugRunDetail } from "./DebugRunDetail";
import { DebugThreadDetail } from "./DebugThreadDetail";
import { DebugThreadsList } from "./DebugThreadsList";

const RETENTION_NOTICE =
  "Debug events expire after 7 days by default; hidden transcripts after 30 days.";

export { DebugThreadsList } from "./DebugThreadsList";
export { DebugThreadDetail } from "./DebugThreadDetail";
export { DebugRunDetail } from "./DebugRunDetail";
export { EventTimeline, EVENT_TYPES } from "./EventTimeline";
export { PayloadViewer } from "./PayloadViewer";
export { formatEventSummary } from "../lib/format";

export interface DebugPanelProps {
  client: CortexClient;
  threadId?: string;
  runId?: string;
  onSelectThread?: (threadId: string) => void;
  onSelectRun?: (threadId: string, runId: string) => void;
  onUnauthorized?: (error: UnauthorizedError) => void;
}

function pushPath(path: string): void {
  if (typeof window === "undefined") return;
  window.history.pushState({}, "", path);
}

export function DebugPanel({
  client,
  threadId,
  runId,
  onSelectThread,
  onSelectRun,
  onUnauthorized,
}: DebugPanelProps) {
  const [internalThreadId, setInternalThreadId] = useState<string | undefined>(
    threadId,
  );
  const [internalRunId, setInternalRunId] = useState<string | undefined>(runId);

  useEffect(() => {
    setInternalThreadId(threadId);
    setInternalRunId(runId);
  }, [threadId, runId]);

  const selectedThreadId = threadId ?? internalThreadId;
  const selectedRunId = runId ?? internalRunId;

  const handleSelectThread = (nextThreadId: string) => {
    if (onSelectThread) {
      onSelectThread(nextThreadId);
      return;
    }
    pushPath(`/console/debug/threads/${encodeURIComponent(nextThreadId)}`);
    setInternalThreadId(nextThreadId);
    setInternalRunId(undefined);
  };

  const handleSelectRun = (nextThreadId: string, nextRunId: string) => {
    if (onSelectRun) {
      onSelectRun(nextThreadId, nextRunId);
      return;
    }
    pushPath(
      `/console/debug/threads/${encodeURIComponent(
        nextThreadId,
      )}?run=${encodeURIComponent(nextRunId)}`,
    );
    setInternalThreadId(nextThreadId);
    setInternalRunId(nextRunId);
  };

  if (selectedThreadId) {
    return (
      <div className="debug-detail-layout">
        <header className="debug-head">
          <p className="caption">{RETENTION_NOTICE}</p>
        </header>
        <DebugThreadDetail
          client={client}
          threadId={selectedThreadId}
          runId={selectedRunId}
          showNotice={false}
          onSelectRun={handleSelectRun}
          onUnauthorized={onUnauthorized}
        />
        {selectedRunId ? (
          <DebugRunDetail
            client={client}
            runId={selectedRunId}
            showNotice={false}
            onUnauthorized={onUnauthorized}
          />
        ) : null}
      </div>
    );
  }

  return (
    <DebugThreadsList
      client={client}
      onSelectThread={handleSelectThread}
      onUnauthorized={onUnauthorized}
    />
  );
}
