import type { SseEventName, SseFrame } from "./types";

function findBoundary(
  buffer: string,
): { index: number; length: number } | null {
  const lf = buffer.indexOf("\n\n");
  const crlf = buffer.indexOf("\r\n\r\n");
  if (lf === -1 && crlf === -1) return null;
  if (lf === -1) return { index: crlf, length: 4 };
  if (crlf === -1) return { index: lf, length: 2 };
  return lf < crlf
    ? { index: lf, length: 2 }
    : { index: crlf, length: 4 };
}

const KNOWN_EVENTS = new Set<SseEventName>([
  "turn",
  "thinking",
  "text",
  "tool_start",
  "tool_done",
  "ask_user",
  "consent_requested",
  "done",
  "error",
]);

export function parseSseEvent(raw: string): SseFrame | null {
  let id: number | null = null;
  let event = "message";
  const dataLines: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "id") {
      const parsed = Number(value);
      if (Number.isFinite(parsed)) id = parsed;
    } else if (field === "event") {
      event = value.trim();
    } else if (field === "data") {
      dataLines.push(value);
    }
  }
  if (id === null && dataLines.length === 0) return null;
  let data: Record<string, unknown> = {};
  if (dataLines.length > 0) {
    const joined = dataLines.join("\n");
    try {
      const parsed: unknown = JSON.parse(joined);
      if (parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)) {
        data = parsed as Record<string, unknown>;
      } else {
        data = { value: parsed };
      }
    } catch {
      data = { raw: joined };
    }
  }
  return {
    id: id ?? 0,
    event: event as SseEventName,
    data,
  };
}

export async function readSseStream(
  body: ReadableStream<Uint8Array>,
  onFrame: (frame: SseFrame) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (value) buffer += decoder.decode(value, { stream: true });
      if (done) buffer += decoder.decode();
      let boundary = findBoundary(buffer);
      while (boundary !== null) {
        const raw = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary.length);
        const frame = parseSseEvent(raw);
        if (frame && KNOWN_EVENTS.has(frame.event)) onFrame(frame);
        boundary = findBoundary(buffer);
      }
      if (done) {
        const tail = buffer.trim();
        if (tail.length > 0) {
          const frame = parseSseEvent(tail);
          if (frame && KNOWN_EVENTS.has(frame.event)) onFrame(frame);
        }
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
}
