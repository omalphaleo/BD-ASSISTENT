/**
 * Component tests for the test-recipient editor, the test clock and its banner (task M5-A9; the
 * admin home list was removed in T-214).
 *
 * Needed so exact-address editing with one Save, the disabled clock controls while real sending
 * is on, the confirmed Reset, the banner's admin-only behaviour (no request for other roles,
 * decision 1) and the re-read after a clock change cannot regress unnoticed. The generated
 * client is faked, so no request is sent. All addresses are synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ClockBanner from "@/components/admin/sending/ClockBanner";
import TestClockPanel from "@/components/admin/sending/TestClockPanel";
import TestRecipientsPanel from "@/components/admin/sending/TestRecipientsPanel";

const mocks = vi.hoisted(() => ({
  getRecipients: vi.fn(),
  putRecipients: vi.fn(),
  getClock: vi.fn(),
  advance: vi.fn(),
  reset: vi.fn(),
}));

vi.mock("@/lib/admin/api", () => ({
  getTestRecipientsSendingTestRecipientsGet: mocks.getRecipients,
  putTestRecipientsSendingTestRecipientsPut: mocks.putRecipients,
  getClockTestClockGet: mocks.getClock,
  advanceClockTestClockAdvancePost: mocks.advance,
  resetClockTestClockResetPost: mocks.reset,
}));
// A plain anchor stands in for next/link, which needs the Next.js router.
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
}));

const fail = (status: number, error: unknown) => ({ error, response: { status } });
const clock = (over: Record<string, unknown> = {}) => ({
  data: {
    offset_seconds: 0,
    shifted: false,
    current_time: "2031-03-10T09:00:00Z",
    real_time: "2031-03-10T09:00:00Z",
    max_offset_days: 365,
    changes_allowed: true,
    ...over,
  },
});

beforeEach(() => {
  vi.resetAllMocks();
  mocks.getRecipients.mockResolvedValue({ data: { addresses: ["a@example.test"], version: 3 } });
  mocks.getClock.mockResolvedValue(clock());
});

describe("TestRecipientsPanel", () => {
  it("adds a normalised address and saves the whole list with the version", async () => {
    mocks.putRecipients.mockResolvedValue({
      data: { addresses: ["a@example.test", "b@example.test"], version: 4 },
    });
    render(<TestRecipientsPanel />);
    await userEvent.type(await screen.findByLabelText("Add an address"), " B@Example.Test ");
    await userEvent.click(screen.getByRole("button", { name: "Add to list" }));
    await userEvent.click(screen.getByRole("button", { name: "Save list" }));
    await waitFor(() =>
      expect(mocks.putRecipients).toHaveBeenCalledWith({
        body: { addresses: ["a@example.test", "b@example.test"], version: 3 },
      }),
    );
    expect(await screen.findByText("The test recipients were saved.")).toBeInTheDocument();
  });

  it("rejects a wildcard and a duplicate locally", async () => {
    render(<TestRecipientsPanel />);
    const box = await screen.findByLabelText("Add an address");
    await userEvent.type(box, "*@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Add to list" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Wildcards and domains");
    await userEvent.clear(box);
    await userEvent.type(box, "A@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Add to list" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already in the list");
    expect(mocks.putRecipients).not.toHaveBeenCalled();
  });

  it("remove: Save stays disabled until the list changes", async () => {
    render(<TestRecipientsPanel />);
    const save = await screen.findByRole("button", { name: "Save list" });
    expect(save).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Remove a@example.test" }));
    expect(screen.getByRole("button", { name: "Save list" })).toBeEnabled();
    expect(screen.getByText(/No test recipients yet/)).toBeInTheDocument();
  });

  it("stale version: offers a reload and never repeats an address in the error", async () => {
    mocks.putRecipients.mockResolvedValue(fail(409, { code: "version_conflict" }));
    render(<TestRecipientsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove a@example.test" }));
    await userEvent.click(screen.getByRole("button", { name: "Save list" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Someone else changed this");
    expect(alert).not.toHaveTextContent("a@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Reload the current list" }));
    await waitFor(() => expect(mocks.getRecipients).toHaveBeenCalledTimes(2));
  });
});

describe("TestClockPanel", () => {
  it("+1 day advances by one day and tells the banner to re-read", async () => {
    mocks.advance.mockResolvedValue(clock({ offset_seconds: 86400, shifted: true }));
    const heard = vi.fn();
    window.addEventListener("alphaleo:test-clock-changed", heard);
    render(<TestClockPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "+1 day" }));
    await waitFor(() => expect(mocks.advance).toHaveBeenCalledWith({ body: { days: 1 } }));
    expect(await screen.findByText("+1 day", { selector: "dd" })).toBeInTheDocument();
    expect(heard).toHaveBeenCalled();
    window.removeEventListener("alphaleo:test-clock-changed", heard);
  });

  it("custom advance: rejects zero and sends the typed parts", async () => {
    mocks.advance.mockResolvedValue(clock({ offset_seconds: 90000, shifted: true }));
    render(<TestClockPanel />);
    await screen.findByRole("form", { name: "Custom advance" });
    await userEvent.click(screen.getByRole("button", { name: "Advance" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("positive amount");
    expect(mocks.advance).not.toHaveBeenCalled();
    await userEvent.clear(screen.getByLabelText("Days"));
    await userEvent.type(screen.getByLabelText("Days"), "2");
    await userEvent.click(screen.getByRole("button", { name: "Advance" }));
    await waitFor(() =>
      expect(mocks.advance).toHaveBeenCalledWith({ body: { days: 2, hours: 0, minutes: 0 } }),
    );
  });

  it("real sending on: every control is disabled and the reason is shown", async () => {
    mocks.getClock.mockResolvedValue(clock({ changes_allowed: false, offset_seconds: 3600, shifted: true }));
    render(<TestClockPanel />);
    expect(await screen.findByText(/cannot change while real sending is on/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+1 day" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Advance" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reset to real time" })).toBeDisabled();
  });

  it("reset needs a confirmation before it calls the server", async () => {
    mocks.getClock.mockResolvedValue(clock({ offset_seconds: 86400, shifted: true }));
    mocks.reset.mockResolvedValue(clock());
    render(<TestClockPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Reset to real time" }));
    expect(mocks.reset).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Yes, reset" }));
    await waitFor(() => expect(mocks.reset).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("The clock is back to real time.")).toBeInTheDocument();
  });

  it("a refusal shows the server's fixed sentence", async () => {
    mocks.advance.mockResolvedValue(fail(422, { code: "offset_out_of_range" }));
    render(<TestClockPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "+1 hour" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("at most 365 days");
  });
});

describe("ClockBanner", () => {
  it("shows for an admin while the clock is shifted, with a link to the clock screen", async () => {
    mocks.getClock.mockResolvedValue(clock({ offset_seconds: 86400, shifted: true }));
    render(<ClockBanner role="admin" />);
    expect(await screen.findByRole("status")).toHaveTextContent("test clock is shifted");
    expect(screen.getByRole("link", { name: "Open the test clock" })).toHaveAttribute(
      "href",
      "/dev-testing/test-clock",
    );
  });

  it("shows nothing for an admin when the clock is not shifted", async () => {
    render(<ClockBanner role="admin" />);
    await waitFor(() => expect(mocks.getClock).toHaveBeenCalled());
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("makes no request and shows nothing for a rep or a manager", () => {
    const { container, rerender } = render(<ClockBanner role="rep" />);
    rerender(<ClockBanner role="manager" />);
    expect(container).toBeEmptyDOMElement();
    expect(mocks.getClock).not.toHaveBeenCalled();
  });

  it("re-reads when the clock screen announces a change", async () => {
    render(<ClockBanner role="admin" />);
    await waitFor(() => expect(mocks.getClock).toHaveBeenCalledTimes(1));
    mocks.getClock.mockResolvedValue(clock({ offset_seconds: 3600, shifted: true }));
    window.dispatchEvent(new Event("alphaleo:test-clock-changed"));
    expect(await screen.findByRole("status")).toHaveTextContent("+1 hour");
  });

  it("a failed read shows nothing instead of an error", async () => {
    mocks.getClock.mockRejectedValue(new Error("offline"));
    const { container } = render(<ClockBanner role="admin" />);
    await waitFor(() => expect(mocks.getClock).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
