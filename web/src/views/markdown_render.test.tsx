import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MarkdownText } from "./MarkdownText";

describe("markdown renderer", () => {
  it("renders the subset as text nodes and copies code", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const source = [
      "# Title",
      "",
      "Line one",
      "Line two with **bold**, *em*, `code` and [safe](https://example.com).",
      "",
      "- item one",
      "",
      "> quoted line",
      "",
      "```ts",
      "const x = 1;",
      "```",
      "",
      "[bad](javascript:alert(1)) <script>alert(1)</script>",
    ].join("\n");

    const { container } = render(<MarkdownText text={source} />);

    expect(screen.getByRole("heading", { level: 1, name: "Title" })).toBeInTheDocument();
    expect(container.querySelectorAll("br").length).toBeGreaterThan(0);
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    expect(screen.getByText("em").tagName).toBe("EM");
    expect(screen.getByText("code").tagName).toBe("CODE");
    const safe = screen.getByRole("link", { name: "safe" });
    expect(safe).toHaveAttribute("href", "https://example.com");
    expect(screen.getByText("item one").closest("li")).not.toBeNull();
    expect(screen.getByText("quoted line").closest("blockquote")).not.toBeNull();
    expect(screen.getByText("ts")).toBeInTheDocument();
    expect(screen.getByText("const x = 1;")).toBeInTheDocument();
    expect(screen.getByText(/^bad/)).toBeInTheDocument();
    expect(screen.queryByText(/javascript:alert/)).toBeNull();
    expect(screen.queryByRole("link", { name: /bad/ })).toBeNull();
    expect(container.querySelectorAll("script")).toHaveLength(0);
    expect(screen.getByText(/alert\(1\)/)).toBeInTheDocument();

    const copy = screen.getByRole("button", { name: "Copy code" });
    fireEvent.click(copy);
    expect(writeText).toHaveBeenCalledWith("const x = 1;");
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(container.querySelector(".md-code pre")).not.toBeNull();
  });
});
