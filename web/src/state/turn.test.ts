import { describe, expect, it } from "vitest";
import type { SseFrame } from "../api/types";
import {
  answerAskUser,
  answerConsent,
  applyFrame,
  emptyTurn,
  pendingConsentTurn,
  resumeCursor,
  type ToolPart,
} from "./turn";

function frame(
  id: number,
  event: SseFrame["event"],
  data: Record<string, unknown>,
): SseFrame {
  return { id, event, data };
}

function toolParts(turn: ReturnType<typeof emptyTurn>): ToolPart[] {
  return turn.parts.filter((part): part is ToolPart => part.kind === "tool");
}

describe("turn reducer", () => {
  it("ask_user final_message not duplicated", () => {
    let turn = applyFrame(
      emptyTurn(),
      frame(1, "turn", {
        turn_id: "turn-1",
        thread_id: "thread-1",
        conversation_id: "conv-1",
        run_id: "run-1",
      }),
    );
    turn = applyFrame(
      turn,
      frame(2, "ask_user", {
        question: "Which layout?",
        options: ["Single", "Split"],
      }),
    );
    turn = applyFrame(
      turn,
      frame(3, "done", {
        final_message: "Which layout?",
        tool_calls: [],
        iterations: 1,
      }),
    );

    const askParts = turn.parts.filter((part) => part.kind === "ask_user");
    const textParts = turn.parts.filter((part) => part.kind === "text");
    expect(askParts).toHaveLength(1);
    expect(textParts).toHaveLength(0);
    expect(turn.status).toBe("complete");
    expect(resumeCursor(turn)).toEqual({ turnId: "turn-1", after: 3 });
  });

  it("tool_done resolves by tool_call_id", () => {
    let turn = applyFrame(
      emptyTurn(),
      frame(1, "turn", { turn_id: "turn-2" }),
    );
    turn = applyFrame(
      turn,
      frame(2, "tool_start", { tool_name: "shell", tool_call_id: "call-1" }),
    );
    turn = applyFrame(
      turn,
      frame(3, "tool_start", { tool_name: "file_read", tool_call_id: "call-2" }),
    );
    turn = applyFrame(
      turn,
      frame(4, "tool_start", { tool_name: "grep", tool_call_id: "call-3" }),
    );
    turn = applyFrame(
      turn,
      frame(5, "tool_done", {
        tool_name: "file_read",
        tool_call_id: "call-2",
        success: false,
        output: "",
        error: "boom",
        execution_time_ms: 12,
      }),
    );
    turn = applyFrame(
      turn,
      frame(6, "tool_done", {
        tool_name: "grep",
        tool_call_id: "call-3",
        success: true,
        output: "match",
        execution_time_ms: 5,
      }),
    );
    turn = applyFrame(
      turn,
      frame(7, "tool_done", {
        tool_name: "orphan",
        tool_call_id: "missing",
        success: true,
        output: "ignored",
      }),
    );

    const tools = toolParts(turn);
    expect(tools).toHaveLength(3);
    const first = tools.find((part) => part.toolCallId === "call-1");
    const second = tools.find((part) => part.toolCallId === "call-2");
    const third = tools.find((part) => part.toolCallId === "call-3");
    expect(first?.status).toBe("running");
    expect(first?.toolName).toBe("shell");
    expect(second?.status).toBe("error");
    expect(second?.error).toBe("boom");
    expect(second?.durationMs).toBe(12);
    expect(third?.status).toBe("success");
    expect(third?.output).toBe("match");
    expect(third?.durationMs).toBe(5);
  });

  it("streams reasoning and text, settles text on done and ignores stale seq", () => {
    let turn = applyFrame(emptyTurn(), frame(1, "turn", { turn_id: "turn-3" }));
    turn = applyFrame(turn, frame(2, "thinking", { message: "plan" }));
    turn = applyFrame(turn, frame(3, "text", { delta: "Hel" }));
    turn = applyFrame(turn, frame(4, "text", { delta: "lo" }));
    const partsBeforeStale = turn.parts;
    turn = applyFrame(turn, frame(2, "text", { delta: "stale" }));
    expect(turn.parts).toBe(partsBeforeStale);
    expect(turn.lastSeq).toBe(4);
    const streaming = turn.parts.find((part) => part.kind === "text");
    expect(streaming?.kind === "text" ? streaming.streaming : null).toBe(true);

    turn = applyFrame(turn, frame(5, "done", { final_message: "Hello" }));
    expect(turn.status).toBe("complete");
    const reasoning = turn.parts.find((part) => part.kind === "reasoning");
    expect(reasoning?.kind === "reasoning" ? reasoning.text : null).toBe("plan");
    const texts = turn.parts.filter((part) => part.kind === "text");
    expect(texts).toHaveLength(1);
    expect(texts[0]?.kind === "text" ? texts[0].text : null).toBe("Hello");
    expect(texts[0]?.kind === "text" ? texts[0].streaming : null).toBe(false);
  });

  it("error frame is terminal with code and settles streaming text", () => {
    let turn = applyFrame(emptyTurn(), frame(1, "turn", { turn_id: "turn-4" }));
    turn = applyFrame(turn, frame(2, "text", { delta: "half" }));
    turn = applyFrame(
      turn,
      frame(3, "error", { error: "Too many steps", code: "max_iterations" }),
    );
    expect(turn.status).toBe("error");
    const text = turn.parts.find((part) => part.kind === "text");
    expect(text?.kind === "text" ? text.streaming : null).toBe(false);
    const error = turn.parts.find((part) => part.kind === "error");
    expect(error).toMatchObject({
      kind: "error",
      message: "Too many steps",
      code: "max_iterations",
      retryable: true,
    });
    expect(resumeCursor(turn)).toEqual({ turnId: "turn-4", after: 3 });
  });

  it("consent options exact and answerConsent freezes after one answer", () => {
    let turn = applyFrame(emptyTurn(), frame(1, "turn", { turn_id: "turn-5" }));
    turn = applyFrame(
      turn,
      frame(2, "consent_requested", {
        tool_name: "fs_write_file",
        tool_call_id: "call-9",
        question: "Allow writing?",
        options: ["deny", "bogus", "approve for this session", "approve"],
      }),
    );
    const consent = turn.parts.find((part) => part.kind === "consent");
    expect(consent?.kind === "consent" ? consent.options : null).toEqual([
      "approve",
      "approve for this session",
      "deny",
    ]);
    if (!consent) throw new Error("missing consent part");

    const bogus = answerConsent(turn, consent.id, "yes please");
    expect(bogus).toBe(turn);

    const answered = answerConsent(turn, consent.id, "approve");
    expect(answered).not.toBe(turn);
    const answeredPart = answered.parts.find((part) => part.id === consent.id);
    expect(
      answeredPart?.kind === "consent" ? answeredPart.answeredLabel : null,
    ).toBe("approve");

    const frozen = answerConsent(answered, consent.id, "deny");
    expect(frozen).toBe(answered);
  });

  it("answerAskUser marks answered once", () => {
    let turn = applyFrame(emptyTurn(), frame(1, "turn", { turn_id: "turn-6" }));
    turn = applyFrame(
      turn,
      frame(2, "ask_user", { question: "Which?", options: ["A", "B"] }),
    );
    const ask = turn.parts.find((part) => part.kind === "ask_user");
    if (!ask) throw new Error("missing ask part");
    const answered = answerAskUser(turn, ask.id);
    expect(answered).not.toBe(turn);
    expect(
      answered.parts.find((part) => part.id === ask.id)?.kind === "ask_user"
        ? (answered.parts.find((part) => part.id === ask.id) as { answered: boolean })
            .answered
        : null,
    ).toBe(true);
    expect(answerAskUser(answered, ask.id)).toBe(answered);
  });

  it("pending consent rehydrates a consent part", () => {
    const turn = pendingConsentTurn({
      conversation_id: "conv-1",
      thread_id: "thread-1",
      run_id: "run-1",
      tool_name: "run_host_command",
      tool_call_id: "call-10",
      question: "Allow running?",
      options: ["approve", "approve for this session", "deny"],
    });
    expect(turn.parts).toHaveLength(1);
    const part = turn.parts[0];
    expect(part).toMatchObject({
      kind: "consent",
      toolName: "run_host_command",
      question: "Allow running?",
      options: ["approve", "approve for this session", "deny"],
      answeredLabel: null,
    });
  });
});
