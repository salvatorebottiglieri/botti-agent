import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AskUserCard } from "./AskUserCard";

describe("ask_user card", () => {
  it("ask_user chips and free-text composer", () => {
    const first = vi.fn();
    const { unmount } = render(
      <AskUserCard
        question="Which layout do you prefer?"
        options={["Single reading column", "Split with debug drawer"]}
        onAnswer={first}
      />,
    );

    fireEvent.click(
      screen.getByRole("button", { name: "Single reading column" }),
    );
    expect(first).toHaveBeenCalledWith("Single reading column");
    expect(
      screen.getByRole("button", { name: "Split with debug drawer" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Single reading column" }),
    ).toBeDisabled();
    expect(screen.getByText(/Answered: Single reading column/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Split with debug drawer" }));
    expect(first).toHaveBeenCalledTimes(1);
    unmount();

    const second = vi.fn();
    render(
      <AskUserCard
        question="Which layout do you prefer?"
        options={["Single reading column", "Split with debug drawer"]}
        onAnswer={second}
      />,
    );

    const input = screen.getByLabelText("Answer");
    expect(input).toBeEnabled();
    fireEvent.change(input, { target: { value: "A custom answer" } });
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    expect(second).toHaveBeenCalledWith("A custom answer");
    expect(screen.getByText(/Answered: A custom answer/)).toBeInTheDocument();
  });
});
