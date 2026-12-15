/**
 * Component tests for the reply settings panel (task M6-B8).
 *
 * Needed because AdminReplySettings.test.ts only covers the pure helpers: nothing checked that
 * the panel loads the server's values, asks for a second click before saving an unusual
 * confidence threshold, sends the versions it was given, and shows the fixed text when the
 * server reports a version conflict. The generated client is faked, so no request is sent.
 * All values are synthetic.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ReplySettingsPanel from "@/components/admin/ReplySettingsPanel";

const mocks = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));

vi.mock("@/lib/api", () => ({
  getReplySettingsAdminReplySettingsGet: mocks.get,
  putReplySettingsAdminReplySettingsPut: mocks.put,
}));

const settings = {
  confidence_threshold: 0.7,
  sla_business_hours_end: "17:00",
  sla_reminder_interval_minutes: 60,
  sla_timezone: "Asia/Kolkata",
  versions: {
    confidence_threshold: 3,
    sla_business_hours_end: 1,
    sla_reminder_interval_minutes: 2,
  },
  bounds: {
    confidence_threshold: { min: 0, max: 1, step: 0.01 },
    sla_reminder_interval_minutes: { min: 60, max: 1440, step: 60 },
    sla_business_hours_end: { format: "HH:MM" },
  },
};

beforeEach(() => {
  vi.resetAllMocks();
  mocks.get.mockResolvedValue({ data: settings });
});

describe("ReplySettingsPanel", () => {
  it("loads the server values and the time zone the deadlines use", async () => {
    render(<ReplySettingsPanel />);

    expect(await screen.findByLabelText(/^Confidence threshold/)).toHaveValue(0.7);
    expect(screen.getByLabelText(/^Close of business/)).toHaveValue("17:00");
    expect(screen.getByLabelText(/^Reminder interval/)).toHaveValue(60);
    expect(screen.getByText(/Asia\/Kolkata local time/)).toBeInTheDocument();
  });

  it("saves a usual value in one click and sends the versions it loaded", async () => {
    mocks.put.mockResolvedValue({ data: { ...settings, confidence_threshold: 0.8 } });
    render(<ReplySettingsPanel />);

    const threshold = await screen.findByLabelText(/^Confidence threshold/);
    await userEvent.clear(threshold);
    await userEvent.type(threshold, "0.8");
    await userEvent.click(screen.getByRole("button", { name: "Save reply settings" }));

    expect(await screen.findByText("Reply settings saved.")).toBeInTheDocument();
    expect(mocks.put).toHaveBeenCalledTimes(1);
    expect(mocks.put.mock.calls[0][0].body).toMatchObject({
      confidence_threshold: 0.8,
      versions: settings.versions,
      confirm_warnings: false,
    });
  });

  it("asks for a second click before saving an unusually low threshold", async () => {
    mocks.put.mockResolvedValue({ data: { ...settings, confidence_threshold: 0.4 } });
    render(<ReplySettingsPanel />);

    const threshold = await screen.findByLabelText(/^Confidence threshold/);
    await userEvent.clear(threshold);
    await userEvent.type(threshold, "0.4");
    await userEvent.click(screen.getByRole("button", { name: "Save reply settings" }));

    // First click: a warning only, nothing is sent.
    expect(await screen.findByText(/Select Save again to confirm/)).toBeInTheDocument();
    expect(mocks.put).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Save and confirm warning" }));
    expect(await screen.findByText("Reply settings saved.")).toBeInTheDocument();
    expect(mocks.put.mock.calls[0][0].body).toMatchObject({
      confidence_threshold: 0.4,
      confirm_warnings: true,
    });
  });

  it("shows the fixed conflict text when the server says the values changed", async () => {
    mocks.put.mockResolvedValue({ error: {}, response: { status: 409 } });
    render(<ReplySettingsPanel />);

    await screen.findByLabelText(/^Confidence threshold/);
    await userEvent.click(screen.getByRole("button", { name: "Save reply settings" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/changed/);
  });

  it("shows a retry when the settings cannot be loaded", async () => {
    mocks.get.mockResolvedValue({ response: { status: 500 } });
    render(<ReplySettingsPanel />);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
