import type { DebugRun } from "../api/types";

function pad(value: number): string {
  return value.toString().padStart(2, "0");
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function formatTokens(count: number | null | undefined): string;
export function formatTokens(run: DebugRun): string;
export function formatTokens(
  value: number | DebugRun | null | undefined,
): string {
  if (value && typeof value === "object") {
    return `${formatTokens(value.prompt_tokens)} + ${formatTokens(
      value.completion_tokens,
    )} = ${formatTokens(value.total_tokens)} tokens`;
  }
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "0";
  }
  return value.toLocaleString("en-US");
}

export function shortId(value: string | null | undefined): string {
  if (!value) return "";
  return value.length <= 8 ? value : value.slice(0, 8);
}

export function formatLatency(ms: number | null | undefined): string {
  return formatDuration(ms);
}

function valueText(value: unknown, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return fallback;
  }
}

function recordOf(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function arrayOf(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function usageText(payload: Record<string, unknown>): string {
  const usage = recordOf(payload.usage);
  const prompt = usage.prompt_tokens ?? payload.prompt_tokens;
  const completion = usage.completion_tokens ?? payload.completion_tokens;
  const total = usage.total_tokens ?? payload.total_tokens;
  if (prompt === undefined && completion === undefined && total === undefined) {
    return "";
  }
  return `${formatTokens(Number(prompt ?? 0))} + ${formatTokens(
    Number(completion ?? 0),
  )} = ${formatTokens(Number(total ?? 0))} tokens`;
}

export interface EventSummary {
  label: string;
  detail: string;
}

export function formatEventSummary(event: {
  event_type: string;
  payload: Record<string, unknown>;
}): EventSummary {
  const payload = event.payload ?? {};
  switch (event.event_type) {
    case "run_started": {
      const goal = payload.goal_id ? ` · goal ${String(payload.goal_id)}` : "";
      return {
        label: "Run started",
        detail: `kind ${valueText(payload.kind, "run")} · status ${valueText(
          payload.status,
          "running",
        )}${goal}`,
      };
    }
    case "thread_routed": {
      const source = payload.source_thread_id ?? payload.from_thread_id;
      const target = payload.target_thread_id ?? payload.to_thread_id;
      const flags = `${payload.created_thread ? " · created thread" : ""}${
        payload.degraded ? " · degraded" : ""
      }`;
      return {
        label: "Thread routed",
        detail: `${valueText(source)} → ${valueText(target)} · reason ${valueText(
          payload.reason,
        )}${flags}`,
      };
    }
    case "context_assembled": {
      const blocks = arrayOf(payload.blocks);
      const dropped = blocks
        .map((block) => recordOf(block).drop_reason)
        .filter((reason): reason is string => typeof reason === "string");
      return {
        label: "Context assembled",
        detail: `${blocks.length} blocks · truncations: ${
          dropped.length > 0 ? dropped.join(", ") : "none"
        }`,
      };
    }
    case "prompt": {
      const messages = arrayOf(payload.messages);
      const tools = arrayOf(payload.tools);
      return {
        label: "Prompt",
        detail: `model ${valueText(payload.model)} · ${messages.length} messages · ${tools.length} tools`,
      };
    }
    case "model_response": {
      const usage = usageText(payload);
      const latency = payload.latency_ms;
      return {
        label: "Model response",
        detail: `decision ${valueText(payload.decision)} · model ${valueText(
          payload.model,
        )}${usage ? ` · ${usage}` : ""}${
          latency !== null && latency !== undefined
            ? ` · latency ${formatDuration(Number(latency))}`
            : ""
        }`,
      };
    }
    case "tool_start": {
      return {
        label: "Tool start",
        detail: `tool ${valueText(payload.tool_name)} · call ${valueText(
          payload.tool_call_id,
        )} · arguments ${valueText(payload.arguments, "{}")}`,
      };
    }
    case "tool_done": {
      const ok = payload.success !== false;
      const duration = payload.duration_ms ?? payload.execution_time_ms;
      return {
        label: "Tool done",
        detail: `tool ${valueText(payload.tool_name)} · call ${valueText(
          payload.tool_call_id,
        )} · ${ok ? "success" : "error"} · duration ${formatDuration(
          duration === null || duration === undefined ? null : Number(duration),
        )}`,
      };
    }
    case "consent_requested": {
      const options = arrayOf(payload.options).map((option) => String(option));
      return {
        label: "Consent requested",
        detail: `tool ${valueText(payload.tool_name)} · question ${valueText(
          payload.question,
        )}${options.length > 0 ? ` · options ${options.join(", ")}` : ""}`,
      };
    }
    case "consent_resolved": {
      const answer = payload.answer ?? payload.decision ?? payload.label;
      return {
        label: "Consent resolved",
        detail: `answer ${valueText(answer)}${
          payload.tool_name ? ` · tool ${String(payload.tool_name)}` : ""
        }`,
      };
    }
    case "thread_summary_updated": {
      const length = payload.chars ?? payload.summary_length ?? payload.length;
      const watermark =
        payload.summary_through_message_id ??
        payload.watermark ??
        payload.through_message_id;
      return {
        label: "Thread summary updated",
        detail: `length ${valueText(length)} chars · watermark ${valueText(
          watermark,
        )}${payload.truncated ? " · truncated" : ""}`,
      };
    }
    case "error": {
      const message = payload.error ?? payload.message;
      return {
        label: "Error",
        detail: `code ${valueText(payload.code)} · ${valueText(message)}`,
      };
    }
    case "run_finished": {
      const usage = usageText(payload);
      const latency = payload.latency_ms;
      return {
        label: "Run finished",
        detail: `status ${valueText(payload.status)} · stop ${valueText(
          payload.stop_reason,
        )}${
          latency !== null && latency !== undefined
            ? ` · latency ${formatDuration(Number(latency))}`
            : ""
        }${usage ? ` · ${usage}` : ""}${
          payload.error ? ` · error ${String(payload.error)}` : ""
        }`,
      };
    }
    default:
      return { label: event.event_type, detail: "" };
  }
}
