/**
 * Tests of the self-dismissing toast and the note dialog's focus behaviour (T-369).
 *
 * Needed because the save confirmation must vanish after five seconds even while the monitor
 * keeps re-rendering, and the note dialog must put the cursor in its field at once. Timers are
 * fake and nothing talks to the network.
 */
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import NoteDialog from "@/components/monitor/NoteDialog";
import Toast, { TOAST_MS } from "@/components/monitor/Toast";

describe("Toast", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("dismisses itself after 5 seconds, not before", () => {
    const onDismiss = vi.fn();
    render(<Toast message="Saved" onDismiss={onDismiss} />);
    expect(TOAST_MS).toBe(5000);
    act(() => vi.advanceTimersByTime(4999));
    expect(onDismiss).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("a parent re-render with a new callback does not restart the timer", () => {
    const first = vi.fn();
    const second = vi.fn();
    const view = render(<Toast message="Saved" onDismiss={first} />);
    act(() => vi.advanceTimersByTime(3000));
    view.rerender(<Toast message="Saved" onDismiss={second} />); // the monitor polls and re-renders
    act(() => vi.advanceTimersByTime(2000));
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1); // the newest callback, at the original 5 s
  });

  it("does not fire after it is unmounted", () => {
    const onDismiss = vi.fn();
    render(<Toast message="Saved" onDismiss={onDismiss} />).unmount();
    act(() => vi.advanceTimersByTime(6000));
    expect(onDismiss).not.toHaveBeenCalled();
  });

  it("can be closed by hand", () => {
    const onDismiss = vi.fn();
    render(<Toast message="Saved" onDismiss={onDismiss} />);
    screen.getByRole("button", { name: "Dismiss" }).click();
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});

describe("NoteDialog", () => {
  it("is a modal that focuses its note field on open", () => {
    render(
      <NoteDialog
        title="Submit"
        label="Overall Change Note (required)"
        confirmLabel="Submit to Admin"
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.getByRole("dialog")).toHaveAttribute("aria-modal", "true");
    expect(
      screen.getByLabelText("Overall Change Note (required)"),
    ).toHaveFocus();
  });

  it("Escape cancels", async () => {
    const onCancel = vi.fn();
    render(
      <NoteDialog
        title="Submit"
        label="Note"
        confirmLabel="Go"
        onConfirm={vi.fn()}
        onCancel={onCancel}
      />,
    );
    const field = screen.getByLabelText("Note");
    field.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
