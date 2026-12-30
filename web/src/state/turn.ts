import { CONSENT_LABELS } from "../lib/consent";
import type { PendingConsent, SseFrame } from "../api/types";

export interface ReasoningPart {
  id: string;
  kind: "reasoning";
  text: string;
}

export interface TextPart {
  id: string;
  kind: "text";
  text: string;
  streaming: boolean;
}

export interface ToolPart {
  id: string;
  kind: "tool";
  toolCallId: string;
  toolName: string;
  status: "running" | "success" | "error";
  durationMs?: number;
  output?: string;
  error?: string;
}

export interface AskUserPart {
  id: string;
  kind: "ask_user";
  question: string;
  options: string[];
  answered: boolean;
  answer?: string;
}

export interface ConsentPart {
  id: string;
  kind: "consent";
  toolName: string;
  question: string;
  options: string[];
  answeredLabel: string | null;
}

export interface ErrorPart {
  id: string;
  kind: "error";
  message: string;
  code: string | null;
  retryable: boolean;
}

export type TurnPart =
  | ReasoningPart
  | TextPart
  | ToolPart
  | AskUserPart
  | ConsentPart
  | ErrorPart;

export interface TurnState {
  id: string | null;
  turnId: string | null;
  threadId: string | null;
  conversationId: string | null;
  runId: string | null;
  lastSeq: number;
  status: "idle" | "streaming" | "disconnected" | "resuming" | "complete" | "error";
  parts: TurnPart[];
}

export function emptyTurn(): TurnState {
  return {
    id: null,
    turnId: null,
    threadId: null,
    conversationId: null,
    runId: null,
    lastSeq: 0,
    status: "idle",
    parts: [],
  };
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function optionalString(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((entry): entry is string => typeof entry === "string");
}

export function normalizeConsentOptions(value: unknown): string[] {
  const raw = asStringArray(value);
  const ordered = CONSENT_LABELS.filter((label) => raw.includes(label));
  return ordered.length === CONSENT_LABELS.length
    ? [...ordered]
    : [...CONSENT_LABELS];
}

function appendReasoning(parts: TurnPart[], delta: string): TurnPart[] {
  if (delta.length === 0) return parts;
  const last = parts[parts.length - 1];
  if (last && last.kind === "reasoning") {
    return [...parts.slice(0, -1), { ...last, text: last.text + delta }];
  }
  const count = parts.filter((part) => part.kind === "reasoning").length;
  return [...parts, { id: `reasoning:${count}`, kind: "reasoning", text: delta }];
}

function appendStreamingText(parts: TurnPart[], delta: string): TurnPart[] {
  if (delta.length === 0) return parts;
  const last = parts[parts.length - 1];
  if (last && last.kind === "text" && last.streaming) {
    return [...parts.slice(0, -1), { ...last, text: last.text + delta }];
  }
  const count = parts.filter((part) => part.kind === "text").length;
  return [
    ...parts,
    { id: `text:${count}`, kind: "text", text: delta, streaming: true },
  ];
}

function settleText(parts: TurnPart[]): TurnPart[] {
  return parts.map((part) =>
    part.kind === "text" && part.streaming
      ? { ...part, streaming: false }
      : part,
  );
}

export function applyFrame(turn: TurnState, frame: SseFrame): TurnState {
  if (frame.id <= turn.lastSeq) return turn;
  const lastSeq = Math.max(turn.lastSeq, frame.id);
  const data = frame.data;
  switch (frame.event) {
    case "turn": {
      const turnId = asString(data.turn_id) ?? turn.turnId;
      return {
        ...turn,
        id: turn.id ?? turnId,
        turnId,
        threadId: asString(data.thread_id) ?? turn.threadId,
        conversationId: asString(data.conversation_id) ?? turn.conversationId,
        runId: asString(data.run_id) ?? turn.runId,
        lastSeq,
        status: "streaming",
      };
    }
    case "thinking": {
      const message = asString(data.message) ?? asString(data.delta) ?? "";
      return {
        ...turn,
        lastSeq,
        status: "streaming",
        parts: appendReasoning(turn.parts, message),
      };
    }
    case "text": {
      const delta = asString(data.delta) ?? asString(data.text) ?? "";
      return {
        ...turn,
        lastSeq,
        status: "streaming",
        parts: appendStreamingText(turn.parts, delta),
      };
    }
    case "tool_start": {
      const callId = asString(data.tool_call_id) ?? "";
      const name = asString(data.tool_name) ?? "tool";
      const existing = callId
        ? turn.parts.find(
            (part) => part.kind === "tool" && part.toolCallId === callId,
          )
        : undefined;
      if (existing && existing.kind === "tool") {
        return {
          ...turn,
          lastSeq,
          status: "streaming",
          parts: turn.parts.map((part) =>
            part.id === existing.id
              ? { ...existing, toolName: name, status: "running" }
              : part,
          ),
        };
      }
      const id = `tool:${callId || String(turn.parts.length)}`;
      const part: ToolPart = {
        id,
        kind: "tool",
        toolCallId: callId,
        toolName: name,
        status: "running",
      };
      return {
        ...turn,
        lastSeq,
        status: "streaming",
        parts: [...turn.parts, part],
      };
    }
    case "tool_done": {
      const callId = asString(data.tool_call_id) ?? "";
      const match = callId
        ? turn.parts.find(
            (part) => part.kind === "tool" && part.toolCallId === callId,
          )
        : undefined;
      if (!match) {
        // Orphan result: dropped, never invents a card.
        return { ...turn, lastSeq, status: "streaming" };
      }
      const success = data.success !== false;
      const duration = data.execution_time_ms;
      return {
        ...turn,
        lastSeq,
        status: "streaming",
        parts: turn.parts.map((part) => {
          if (part.id !== match.id || part.kind !== "tool") return part;
          return {
            ...part,
            status: success ? "success" : "error",
            output: optionalString(data.output),
            error: optionalString(data.error),
            durationMs:
              typeof duration === "number" && Number.isFinite(duration)
                ? duration
                : undefined,
          };
        }),
      };
    }
    case "ask_user": {
      const question = asString(data.question) ?? "";
      const options = asStringArray(data.options);
      const already = turn.parts.some(
        (part) => part.kind === "ask_user" && part.question === question,
      );
      if (already) return { ...turn, lastSeq, status: "streaming" };
      const part: AskUserPart = {
        id: `ask:${question}`,
        kind: "ask_user",
        question,
        options,
        answered: false,
      };
      return { ...turn, lastSeq, status: "streaming", parts: [...turn.parts, part] };
    }
    case "consent_requested": {
      const callId = asString(data.tool_call_id) ?? "";
      const toolName = asString(data.tool_name) ?? "tool";
      const question = asString(data.question) ?? "";
      const id = `consent:${callId || String(turn.parts.length)}`;
      const already = turn.parts.some((part) => part.id === id);
      if (already) return { ...turn, lastSeq, status: "streaming" };
      const part: ConsentPart = {
        id,
        kind: "consent",
        toolName,
        question,
        options: normalizeConsentOptions(data.options),
        answeredLabel: null,
      };
      return { ...turn, lastSeq, status: "streaming", parts: [...turn.parts, part] };
    }
    case "error": {
      const message =
        asString(data.error) ?? asString(data.message) ?? "Chat failed";
      const code = asString(data.code);
      const settled = settleText(turn.parts);
      const part: ErrorPart = {
        id: `error:${settled.length}`,
        kind: "error",
        message,
        code,
        retryable: true,
      };
      return {
        ...turn,
        lastSeq,
        status: "error",
        parts: [...settled, part],
      };
    }
    case "done": {
      const finalMessage = asString(data.final_message);
      let parts = settleText(turn.parts);
      if (finalMessage !== null) {
        const duplicatesAsk = parts.some(
          (part) =>
            part.kind === "ask_user" && part.question.trim() === finalMessage.trim(),
        );
        const duplicatesText = parts.some(
          (part) => part.kind === "text" && part.text.trim() === finalMessage.trim(),
        );
        if (!duplicatesAsk && !duplicatesText) {
          const count = parts.filter((part) => part.kind === "text").length;
          parts = [
            ...parts,
            { id: `text:${count}`, kind: "text", text: finalMessage, streaming: false },
          ];
        }
      }
      return {
        ...turn,
        lastSeq,
        status: "complete",
        parts,
      };
    }
    default:
      return { ...turn, lastSeq };
  }
}

export function resumeCursor(
  turn: TurnState,
): { turnId: string; after: number } | null {
  if (!turn.turnId) return null;
  return { turnId: turn.turnId, after: turn.lastSeq };
}

export function answerConsent(
  turn: TurnState,
  partId: string,
  label: string,
): TurnState {
  if (!(CONSENT_LABELS as readonly string[]).includes(label)) return turn;
  let changed = false;
  const parts = turn.parts.map((part) => {
    if (
      part.id === partId &&
      part.kind === "consent" &&
      part.answeredLabel === null
    ) {
      changed = true;
      return { ...part, answeredLabel: label };
    }
    return part;
  });
  return changed ? { ...turn, parts } : turn;
}

export function answerAskUser(
  turn: TurnState,
  partId: string,
  answer?: string,
): TurnState {
  let changed = false;
  const parts = turn.parts.map((part) => {
    if (part.id === partId && part.kind === "ask_user" && !part.answered) {
      changed = true;
      return {
        ...part,
        answered: true,
        ...(answer !== undefined ? { answer } : {}),
      };
    }
    return part;
  });
  return changed ? { ...turn, parts } : turn;
}

export function pendingConsentTurn(pending: PendingConsent): TurnState {
  const part: ConsentPart = {
    id: `consent:${pending.tool_call_id}`,
    kind: "consent",
    toolName: pending.tool_name,
    question: pending.question,
    options: normalizeConsentOptions(pending.options),
    answeredLabel: null,
  };
  return {
    ...emptyTurn(),
    id: `pending:${pending.tool_call_id}`,
    threadId: pending.thread_id ?? null,
    conversationId: pending.conversation_id ?? null,
    runId: pending.run_id ?? null,
    parts: [part],
  };
}
