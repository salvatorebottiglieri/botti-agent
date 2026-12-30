import { useState } from "react";
import { formatDuration } from "../lib/format";

interface ToolCardProps {
  toolName: string;
  status: "running" | "success" | "error";
  durationMs?: number;
  output?: string;
  error?: string;
}

export function ToolCard({
  toolName,
  status,
  durationMs,
  output,
  error,
}: ToolCardProps) {
  const [open, setOpen] = useState(false);
  const hasError = typeof error === "string" && error.length > 0;
  const hasOutput = typeof output === "string" && output.length > 0;

  return (
    <section
      className={`tool-card tool-${status}`}
      aria-label={`Tool ${toolName}`}
    >
      <button
        type="button"
        className="tool-head"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span className="badge">{status}</span>
        <span className="tool-name mono">{toolName}</span>
        {durationMs !== undefined ? (
          <span className="muted mono">{formatDuration(durationMs)}</span>
        ) : null}
        <span className="muted caption">
          {open ? "Hide details" : "Details"}
        </span>
      </button>
      {open ? (
        <div className="tool-detail">
          {hasError ? (
            <div>
              <span className="caption">Error</span>
              <pre className="tool-output">{error}</pre>
            </div>
          ) : null}
          {hasOutput ? (
            <div>
              <span className="caption">Output</span>
              <pre className="tool-output">{output}</pre>
            </div>
          ) : null}
          {!hasError && !hasOutput ? (
            <p className="card-body muted">No output recorded.</p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
