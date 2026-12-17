/**
 * Component tests for the sending-limits form and the default time zone field (task M5-A9).
 *
 * Needed so the whole-form save with versions, the conflict warning that needs "Save anyway"
 * (D-083), the stale-version reload and the server's rule texts cannot regress unnoticed. The
 * generated client is faked, so no request is sent. All values are synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import DefaultTimezoneField from "@/components/admin/sending/DefaultTimezoneField";
import LimitsForm from "@/components/admin/sending/LimitsForm";

const mocks = vi.hoisted(() => ({
  getLimits: vi.fn(),
  putLimits: vi.fn(),
  getZone: vi.fn(),
  putZone: vi.fn(),
}));

vi.mock("@/lib/admin/api", () => ({
  getLimitsSendingLimitsGet: mocks.getLimits,
  putLimitsSendingLimitsPut: mocks.putLimits,
  getDefaultTimezoneSendingDefaultTimezoneGet: mocks.getZone,
  putDefaultTimezoneSendingDefaultTimezonePut: mocks.putZone,
}));

const limits = {
  values: {
    mailbox_daily_cap: 30,
    mailbox_hourly_cap: 8,
    person_contact_limit: 3,
    min_gap_business_days: 2,
    company_daily_cap: 2,
    cooling_off_days: 90,
    window_start: "09:00",
    window_end: "17:00",
  },
  versions: { mailbox_daily_cap: 1 },
};
const fail = (status: number, error: unknown) => ({ error, response: { status } });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.getLimits.mockResolvedValue({ data: limits });
  mocks.getZone.mockResolvedValue({ data: { name: "Asia/Kolkata", version: 1 } });
});

describe("read-only mode for a rep (T-547)", () => {
  it("limits: shows the values, disables every input and offers no Save button", async () => {
    render(<LimitsForm readOnly />);
    const daily = await screen.findByLabelText(/^Daily Limit per Mailbox/);

    expect(daily).toHaveValue("30");
    expect(daily).toBeDisabled();
    expect(screen.getByText(/read-only for your role/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save limits" })).not.toBeInTheDocument();
    expect(mocks.putLimits).not.toHaveBeenCalled();
  });

  it("time zone: shows the zone, the input is read-only and there is no Save button", async () => {
    render(<DefaultTimezoneField readOnly />);
    const zone = await screen.findByRole("textbox", { name: /^Default time zone/ });

    expect(zone).toHaveValue("Asia/Kolkata");
    expect(zone).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Save time zone" })).not.toBeInTheDocument();
  });
});

describe("LimitsForm", () => {
  it("loads the values and saves the whole form with the loaded versions", async () => {
    mocks.putLimits.mockResolvedValue({ data: limits });
    render(<LimitsForm />);
    const daily = await screen.findByLabelText(/^Daily Limit per Mailbox/);
    expect(daily).toHaveValue("30");
    await userEvent.clear(daily);
    await userEvent.type(daily, "40");
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    await waitFor(() => expect(mocks.putLimits).toHaveBeenCalledTimes(1));
    const body = mocks.putLimits.mock.calls[0][0].body;
    expect(body.values.mailbox_daily_cap).toBe(40);
    expect(body.versions).toEqual({ mailbox_daily_cap: 1 });
    expect(body.confirm_conflicts).toBe(false);
    expect(await screen.findByText("The sending limits were saved.")).toBeInTheDocument();
  });

  it("blocks a non-numeric value live: red field, inline error, Save disabled, no server call", async () => {
    render(<LimitsForm />);
    const daily = await screen.findByLabelText(/^Daily Limit per Mailbox/);
    await userEvent.clear(daily);
    await userEvent.type(daily, "abc");
    expect(daily).toHaveAttribute("aria-invalid", "true");
    expect(daily).toHaveClass("input-invalid");
    expect(screen.getByText("Maximum emails per day must be between 1 and 960.")).toBeInTheDocument();
    expect(screen.getByText(/Fix the highlighted setting errors above/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save limits" })).toBeDisabled();
    expect(mocks.putLimits).not.toHaveBeenCalled();
  });

  it("flags a daily limit above 960 as you type and clears the error when fixed", async () => {
    render(<LimitsForm />);
    const daily = await screen.findByLabelText(/^Daily Limit per Mailbox/);
    await userEvent.clear(daily);
    await userEvent.type(daily, "961");
    expect(screen.getByText("Maximum emails per day must be between 1 and 960.")).toBeInTheDocument();
    await userEvent.clear(daily);
    await userEvent.type(daily, "960");
    // 960/day over 8h needs 120/hr; the hourly cap of 8 is only a warning, never an error.
    expect(screen.queryByText("Maximum emails per day must be between 1 and 960.")).toBeNull();
    expect(screen.getByRole("button", { name: "Save limits" })).toBeEnabled();
    expect(screen.getByText(/cannot be reached\. Set hourly limit to at least 120\/hr/)).toBeInTheDocument();
  });

  it("shows the hourly pace hint and blocks an hourly cap above the window ceiling", async () => {
    render(<LimitsForm />);
    const daily = await screen.findByLabelText(/^Daily Limit per Mailbox/);
    const hourly = screen.getByLabelText(/^Hourly Limit per Mailbox/);
    expect(
      screen.getByText("Recommended pace for 30/day over 8h: 4 emails/hr (max allowed: 30/hr)."),
    ).toBeInTheDocument();
    await userEvent.clear(daily);
    await userEvent.type(daily, "960");
    await userEvent.clear(hourly);
    await userEvent.type(hourly, "121");
    expect(screen.getByText(/maximum allowed hourly cap is 120\/hr/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save limits" })).toBeDisabled();
  });

  it("flags a cadence tighter than the minimum days between emails", async () => {
    render(<LimitsForm />);
    const gaps = await screen.findByLabelText(/^Follow-up Intervals/);
    await userEvent.clear(gaps);
    await userEvent.type(gaps, "0,1,3");
    expect(
      screen.getByText(/Step 1 to Step 2 has a 1-day gap, which violates the minimum 2 days/),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save limits" })).toBeDisabled();
  });

  it("conflict: shows the warnings and resends with confirm only after Save anyway", async () => {
    mocks.putLimits
      .mockResolvedValueOnce(
        fail(409, { code: "limit_conflict", warnings: ["contact_limit_below_sequence_length"] }),
      )
      .mockResolvedValueOnce({ data: limits });
    render(<LimitsForm />);
    await screen.findByLabelText(/^Daily Limit per Mailbox/);
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    expect(await screen.findByText(/lower than the 3-email sequence/)).toBeInTheDocument();
    expect(mocks.putLimits).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: "Save anyway" }));
    await waitFor(() => expect(mocks.putLimits).toHaveBeenCalledTimes(2));
    expect(mocks.putLimits.mock.calls[1][0].body.confirm_conflicts).toBe(true);
  });

  it("stale version: tells the admin to reload and reloading refetches the limits", async () => {
    mocks.putLimits.mockResolvedValue(fail(409, { code: "version_conflict" }));
    render(<LimitsForm />);
    await screen.findByLabelText(/^Daily Limit per Mailbox/);
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Someone else changed this");
    await userEvent.click(screen.getByRole("button", { name: "Reload the current values" }));
    await waitFor(() => expect(mocks.getLimits).toHaveBeenCalledTimes(2));
  });

  it("rule break: lists the server's problems", async () => {
    mocks.putLimits.mockResolvedValue(
      fail(422, { code: "invalid_value", problems: ["mailbox_hourly_cap must not be above mailbox_daily_cap"] }),
    );
    render(<LimitsForm />);
    await screen.findByLabelText(/^Daily Limit per Mailbox/);
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    expect(await screen.findByText(/must not be above/)).toBeInTheDocument();
  });

  it("read failure: shows the error and no form", async () => {
    mocks.getLimits.mockResolvedValue(fail(403, undefined));
    render(<LimitsForm />);
    expect(await screen.findByRole("alert")).toHaveTextContent("not allowed");
    expect(screen.queryByRole("button", { name: "Save limits" })).not.toBeInTheDocument();
  });
});

describe("DefaultTimezoneField", () => {
  it("saves the typed zone with its own version", async () => {
    mocks.putZone.mockResolvedValue({ data: { name: "Europe/London", version: 2 } });
    render(<DefaultTimezoneField />);
    const field = await screen.findByLabelText(/Default time zone/, { selector: "input" });
    await userEvent.clear(field);
    await userEvent.type(field, "Europe/London");
    await userEvent.click(screen.getByRole("button", { name: "Save time zone" }));
    await waitFor(() =>
      expect(mocks.putZone).toHaveBeenCalledWith({ body: { name: "Europe/London", version: 1 } }),
    );
    expect(await screen.findByText("The default time zone was saved.")).toBeInTheDocument();
  });

  it("an unknown zone: shows the server's problem text", async () => {
    mocks.putZone.mockResolvedValue(
      fail(422, { code: "invalid_value", problems: ["not a time zone name"] }),
    );
    render(<DefaultTimezoneField />);
    await screen.findByLabelText(/Default time zone/, { selector: "input" });
    await userEvent.click(screen.getByRole("button", { name: "Save time zone" }));
    expect(await screen.findByText("not a time zone name")).toBeInTheDocument();
  });
});
