import type { DebugEvent } from "../api/types";
import {
  formatDateTime,
  formatDuration,
  formatEventSummary,
} from "../lib/format";
import { PayloadViewer } from "./PayloadViewer";

export const EVENT_TYPES = [
  "run_started",
  "thread_routed",
  "context_assembled",
  "prompt",
  "model_response",
  "tool_start",
  "tool_done",
  "consent_requested",
  "consent_resolved",
  "thread_summary_updated",
  "error",
  "run_finished",
] as const;

export type DebugEventType = (typeof EVENT_TYPES)[number];

function display(value: unknown, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value);
  } catch {
    return fallback;
  }
}

function compactJson(value: unknown): string {
  if (value === undefined || value === null) return "{}";
  try {
    return JSON.stringify(value) ?? "{}";
  } catch {
    return "{}";
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function EventDetail({ event }: { event: DebugEvent }) {
  const payload = event.payload ?? {};
  const summary = formatEventSummary(event);

  switch (event.event_type) {
    case "context_assembled": {
      const blocks = asArray(payload.blocks ?? payload.manifest).map(asRecord);
      const degraded = asArray(payload.degraded_dimensions).map((value) =>
        String(value),
      );
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          {blocks.length > 0 ? (
            <table className="manifest-table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Count</th>
                  <th scope="col">Dropped</th>
                  <th scope="col">Drop reason</th>
                </tr>
              </thead>
              <tbody>
                {blocks.map((block, index) => {
                  const name = display(block.name, `block-${index}`);
                  const dropReason = block.drop_reason;
                  const truncated = Boolean(block.truncated);
                  return (
                    <tr key={`${name}-${index}`}>
                      <td className="mono">{name}</td>
                      <td className="mono">
                        {display(block.count ?? block.item_count, "0")}
                      </td>
                      <td className="mono">
                        {dropReason ? "yes" : truncated ? "partial" : "no"}
                      </td>
                      <td className="mono">
                        {dropReason === null || dropReason === undefined
                          ? "—"
                          : String(dropReason)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : null}
          {degraded.length > 0 ? (
            <p className="caption">Degraded dimensions: {degraded.join(", ")}</p>
          ) : null}
        </div>
      );
    }
    case "prompt": {
      const messages = asArray(payload.messages);
      const tools = asArray(payload.tools).map((tool) => display(tool));
      const systemContext = asArray(payload.system_context);
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            model {display(payload.model)} · {messages.length} messages ·{" "}
            {tools.length} tools
            {tools.length > 0 ? ` (${tools.join(", ")})` : ""}
            {systemContext.length > 0
              ? ` · ${systemContext.length} system context entries`
              : ""}
          </p>
        </div>
      );
    }
    case "model_response": {
      const reasoning = payload.reasoning;
      const text = payload.text;
      const toolCalls = asArray(payload.tool_calls).map(asRecord);
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            model {display(payload.model)} · decision {display(payload.decision)} ·{" "}
            {display(payload.latency_ms)} ms
            {payload.stop_reason ? ` · stop ${display(payload.stop_reason)}` : ""}
          </p>
          {reasoning ? (
            <p className="card-body">Reasoning: {display(reasoning)}</p>
          ) : null}
          {text ? <p className="card-body">Text: {display(text)}</p> : null}
          {toolCalls.length > 0 ? (
            <ul className="inline-list">
              {toolCalls.map((call, index) => (
                <li key={`${display(call.id, String(index))}-${index}`} className="mono">
                  tool call {display(call.name)} · {display(call.id)} ·{" "}
                  {compactJson(call.arguments)}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      );
    }
    case "tool_start":
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            tool {display(payload.tool_name)} · call {display(payload.tool_call_id)}{" "}
            · arguments {compactJson(payload.arguments)}
          </p>
        </div>
      );
    case "tool_done": {
      const output = payload.output;
      const error = payload.error;
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            tool {display(payload.tool_name)} · call {display(payload.tool_call_id)}{" "}
            · {payload.success === false ? "error" : "success"}
          </p>
          {output !== null && output !== undefined && output !== "" ? (
            <p className="card-body">Output: {display(output)}</p>
          ) : null}
          {error ? <p className="bad-text">Error: {display(error)}</p> : null}
        </div>
      );
    }
    case "consent_requested": {
      const options = asArray(payload.options).map((option) => String(option));
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted">
            tool {display(payload.tool_name)} · call {display(payload.tool_call_id)}
          </p>
          <p className="card-body">Question: {display(payload.question)}</p>
          {options.length > 0 ? (
            <ul className="inline-list" aria-label="Consent options">
              {options.map((option, index) => (
                <li key={`${option}-${index}`}>
                  <span className="chip">{option}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      );
    }
    case "consent_resolved": {
      const answer = payload.answer ?? payload.decision ?? payload.label;
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            Answer: {display(answer)}
            {payload.tool_name ? ` · tool ${display(payload.tool_name)}` : ""}
          </p>
        </div>
      );
    }
    case "thread_summary_updated": {
      const length = payload.chars ?? payload.summary_length ?? payload.length;
      const watermark =
        payload.summary_through_message_id ??
        payload.watermark ??
        payload.through_message_id;
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            length {display(length, "0")} chars · watermark{" "}
            {display(watermark)}
          </p>
        </div>
      );
    }
    case "error":
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="bad-text mono">
            code {display(payload.code)} · {display(payload.error ?? payload.message)}
          </p>
        </div>
      );
    case "run_finished":
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail}</p>
          <p className="muted mono">
            status {display(payload.status)} · stop{" "}
            {display(payload.stop_reason)} · latency{" "}
            {formatDuration(
              payload.latency_ms === null || payload.latency_ms === undefined
                ? null
                : Number(payload.latency_ms),
            )}
            {payload.latency_ms !== null &&
            payload.latency_ms !== undefined
              ? ` (${display(payload.latency_ms)} ms)`
              : ""}
            {payload.error ? ` · error ${display(payload.error)}` : ""}
          </p>
        </div>
      );
    default:
      return (
        <div className="event-detail">
          <p className="card-body">{summary.detail || summary.label}</p>
        </div>
      );
  }
}

export function EventTimeline({
  events,
  emptyMessage = "No events match the current filters.",
}: {
  events: DebugEvent[];
  emptyMessage?: string;
}) {
  if (events.length === 0) {
    return <p className="muted">{emptyMessage}</p>;
  }
  const ordered = [...events].sort((first, second) => first.seq - second.seq);
  return (
    <ol className="timeline" aria-label="Run timeline">
      {ordered.map((event) => {
        const summary = formatEventSummary(event);
        return (
          <li
            key={`${event.id}-${event.seq}`}
            className="timeline-row"
            data-event-type={event.event_type}
            data-seq={event.seq}
          >
            <div className="card-head">
              <span className="badge">{summary.label}</span>
              <code className="mono">{event.event_type}</code>
              <span className="muted mono">seq {event.seq}</span>
              <span className="muted mono">{formatDateTime(event.created_at)}</span>
            </div>
            <EventDetail event={event} />
            <PayloadViewer payload={event.payload} />
          </li>
        );
      })}
    </ol>
  );
}
