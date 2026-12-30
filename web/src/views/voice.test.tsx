import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { VoiceSlot } from "./VoiceSlot";
import { VoicePlaceholder } from "./VoicePlaceholder";

describe("voice placeholder", () => {
  it("voice slot is disabled placeholder", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    render(<VoiceSlot />);

    const button = screen.getByRole("button", {
      name: "Voice call — coming with the voice workstream",
    });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute(
      "title",
      "Voice call — coming with the voice workstream",
    );
    fireEvent.click(button);
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();

    render(<VoicePlaceholder />);
    expect(screen.getByRole("heading", { name: "Voice calls are coming" })).toBeInTheDocument();
  });
});
