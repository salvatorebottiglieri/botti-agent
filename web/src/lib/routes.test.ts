import { describe, expect, it } from "vitest";
import { parseRoute } from "./routes";

describe("routes", () => {
  it("parses /console and /console/debug deep links", () => {
    expect(parseRoute("/console", "")).toEqual({ name: "conversation" });
    expect(parseRoute("/console/", "")).toEqual({ name: "conversation" });
    expect(parseRoute("/console/debug", "")).toEqual({ name: "debug" });
    expect(parseRoute("/console/debug/", "")).toEqual({ name: "debug" });
    expect(parseRoute("/console/debug/threads/thread-1", "")).toEqual({
      name: "debug",
      threadId: "thread-1",
    });
    expect(
      parseRoute("/console/debug/threads/thread-1", "?run=run-9"),
    ).toEqual({
      name: "debug",
      threadId: "thread-1",
      runId: "run-9",
    });
    expect(
      parseRoute("/console/debug/threads/thread-1?run=run-9", ""),
    ).toEqual({
      name: "debug",
      threadId: "thread-1",
      runId: "run-9",
    });
    expect(parseRoute("/console/voice", "")).toEqual({ name: "voice" });
  });
});
