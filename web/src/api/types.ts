export interface ConversationMessage {
  id: string;
  role: string;
  content: string;
  tool_calls: unknown[] | null;
  tool_call_id: string | null;
  created_at: string;
}

export interface ConversationTurn {
  thread_id: string;
  run_id: string | null;
  thread_kind: string;
  started_at: string;
  messages: ConversationMessage[];
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
}

export interface ConversationPage {
  conversation: Conversation;
  turns: ConversationTurn[];
  next_before: string | null;
}

export interface PendingConsent {
  conversation_id: string;
  thread_id: string;
  run_id: string | null;
  tool_name: string;
  tool_call_id: string;
  question: string;
  options: string[];
}

export type SseEventName =
  | "turn"
  | "thinking"
  | "text"
  | "tool_start"
  | "tool_done"
  | "ask_user"
  | "consent_requested"
  | "done"
  | "error";

export interface SseFrame {
  id: number;
  event: SseEventName;
  data: Record<string, unknown>;
}

export interface DebugThreadSummary {
  id: string;
  conversation_id: string;
  kind: string;
  state: string;
  title: string;
  summary: string | null;
  message_count: number;
  run_count: number;
  last_activity_at: string;
  created_at: string;
}

export interface DebugThreadParams {
  q?: string;
  kind?: string;
  state?: string;
  limit?: number;
  before?: string;
}

export interface DebugThreadPage {
  items: DebugThreadSummary[];
  next_before: string | null;
}

export interface DebugRun {
  id: string;
  conversation_id: string;
  thread_id: string;
  kind: string;
  status: string;
  stop_reason: string | null;
  goal_id: string | null;
  started_at: string | null;
  ended_at: string | null;
  latency_ms: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  error: string | null;
  metadata: Record<string, unknown>;
}

export interface DebugThreadMessage {
  id: string;
  thread_id: string;
  run_id: string | null;
  role: string;
  content: string;
  tool_calls: unknown[] | null;
  tool_call_id: string | null;
  created_at: string;
}

export interface DebugThreadDetail {
  thread: DebugThreadSummary;
  runs: DebugRun[];
  messages: DebugThreadMessage[];
  next_before?: string | null;
}

export interface DebugEvent {
  id: number;
  run_id: string;
  conversation_id: string;
  thread_id: string;
  seq: number;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface DebugEventPage {
  events: DebugEvent[];
  next_after_seq: number | null;
}
