import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConsentCard } from "./ConsentCard";

describe("consent card", () => {
  it("exact labels frozen after one answer", () => {
    const onAnswer = vi.fn();
    render(
      <ConsentCard
        toolName="fs_write_file"
        question="Allow writing docs/specs/web-console.md?"
        onAnswer={onAnswer}
      />,
    );

    const buttons = screen.getAllByRole("button");
    expect(buttons.map((button) => button.textContent)).toEqual([
      "approve",
      "approve for this session",
      "deny",
    ]);

    fireEvent.click(buttons[0]);
    expect(onAnswer).toHaveBeenCalledTimes(1);
    expect(onAnswer).toHaveBeenCalledWith("approve");
    for (const button of buttons) expect(button).toBeDisabled();
    fireEvent.click(buttons[0]);
    fireEvent.click(buttons[2]);
    expect(onAnswer).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Answered: approve/)).toBeInTheDocument();
  });

  it("never auto-approves and sends exact label", () => {
    const onAnswer = vi.fn();
    render(
      <ConsentCard
        toolName="run_host_command"
        question="Allow running the command?"
        onAnswer={onAnswer}
      />,
    );

    expect(onAnswer).not.toHaveBeenCalled();
    expect(
      screen
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["approve", "approve for this session", "deny"]);
    fireEvent.click(
      screen.getByRole("button", { name: "approve for this session" }),
    );
    expect(onAnswer).toHaveBeenCalledTimes(1);
    expect(onAnswer).toHaveBeenCalledWith("approve for this session");
    // No timer or effect may ever send a second answer or auto-approve.
    expect(onAnswer).toHaveBeenCalledTimes(1);
  });
});
