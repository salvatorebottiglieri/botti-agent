import { describe, expect, it } from "vitest";
import { parseInline, parseMarkdown, safeLinkTarget } from "./markdown";

describe("markdown", () => {
  it("subset and prefixes", () => {
    const source = [
      "# Title",
      "",
      "Paragraph line one",
      "line two",
      "",
      "- first",
      "- second",
      "",
      "* star item",
      "",
      "1. one",
      "2. two",
      "",
      "> quoted",
      "> lines",
      "",
      "```python",
      "def report(run):",
      "    return run",
      "```",
      "",
      "**bold** and *italic* and `code`",
    ].join("\n");
    const blocks = parseMarkdown(source);
    expect(blocks).toContainEqual({ type: "heading", level: 1, text: "Title" });
    expect(blocks).toContainEqual({
      type: "paragraph",
      text: "Paragraph line one\nline two",
    });
    expect(blocks).toContainEqual({
      type: "list",
      ordered: false,
      items: ["first", "second"],
    });
    expect(blocks).toContainEqual({
      type: "list",
      ordered: false,
      items: ["star item"],
    });
    expect(blocks).toContainEqual({
      type: "list",
      ordered: true,
      items: ["one", "two"],
    });
    expect(blocks).toContainEqual({ type: "quote", text: "quoted\nlines" });
    expect(blocks).toContainEqual({
      type: "code",
      language: "python",
      code: "def report(run):\n    return run",
    });

    expect(parseMarkdown("## Two\n### Three\n#### Four")).toEqual([
      { type: "heading", level: 2, text: "Two" },
      { type: "heading", level: 3, text: "Three" },
      { type: "paragraph", text: "#### Four" },
    ]);

    const tricky = "# H\n```python\nopen fence **bold *em `code [x](javascript:y)\n";
    for (let size = 0; size <= tricky.length; size += 1) {
      expect(() => parseMarkdown(tricky.slice(0, size))).not.toThrow();
      expect(() => parseInline(tricky.slice(0, size))).not.toThrow();
    }
    const unterminated = parseMarkdown("```python\nstill code");
    expect(unterminated).toEqual([
      { type: "code", language: "python", code: "still code" },
    ]);
    expect(parseInline("**unterminated")).toEqual([
      { type: "text", text: "**unterminated" },
    ]);
    expect(parseInline("*unterminated")).toEqual([
      { type: "text", text: "*unterminated" },
    ]);
    expect(parseInline("`unterminated")).toEqual([
      { type: "text", text: "`unterminated" },
    ]);
    expect(parseInline("Use `**not bold**` here")).toEqual([
      { type: "text", text: "Use " },
      { type: "code", text: "**not bold**" },
      { type: "text", text: " here" },
    ]);
    expect(parseInline("**bold** and *italic*")).toEqual([
      { type: "strong", children: [{ type: "text", text: "bold" }] },
      { type: "text", text: " and " },
      { type: "em", children: [{ type: "text", text: "italic" }] },
    ]);
  });

  it("safe links only", () => {
    expect(safeLinkTarget("https://example.com/a")).toBe("https://example.com/a");
    expect(safeLinkTarget("http://example.com")).toBe("http://example.com");
    expect(safeLinkTarget("mailto:owner@example.com")).toBe(
      "mailto:owner@example.com",
    );
    expect(safeLinkTarget("javascript:alert(1)")).toBeNull();
    expect(safeLinkTarget("JavaScript:alert(1)")).toBeNull();
    expect(safeLinkTarget("data:text/html,hi")).toBeNull();
    expect(safeLinkTarget("/relative/path")).toBeNull();
    expect(safeLinkTarget("ftp://example.com")).toBeNull();

    expect(parseInline("[ok](https://example.com)")).toEqual([
      { type: "link", label: "ok", href: "https://example.com" },
    ]);
    const unsafe = parseInline("[click](javascript:alert(1))");
    expect(unsafe.some((node) => node.type === "link")).toBe(false);
    expect(unsafe).toEqual([{ type: "text", text: "click" }]);
    expect(parseInline("[mail](mailto:owner@example.com)")).toEqual([
      { type: "link", label: "mail", href: "mailto:owner@example.com" },
    ]);
  });
});
