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

describe("LimitsForm", () => {
  it("loads the values and saves the whole form with the loaded versions", async () => {
    mocks.putLimits.mockResolvedValue({ data: limits });
    render(<LimitsForm />);
    const daily = await screen.findByLabelText("Maximum emails per sending account in one day");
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

  it("blocks a non-numeric value locally without calling the server", async () => {
    render(<LimitsForm />);
    const daily = await screen.findByLabelText("Maximum emails per sending account in one day");
    await userEvent.clear(daily);
    await userEvent.type(daily, "abc");
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("enter a whole number");
    expect(mocks.putLimits).not.toHaveBeenCalled();
  });

  it("conflict: shows the warnings and resends with confirm only after Save anyway", async () => {
    mocks.putLimits
      .mockResolvedValueOnce(
        fail(409, { code: "limit_conflict", warnings: ["contact_limit_below_sequence_length"] }),
      )
      .mockResolvedValueOnce({ data: limits });
    render(<LimitsForm />);
    await screen.findByLabelText("Maximum emails per sending account in one day");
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
    await screen.findByLabelText("Maximum emails per sending account in one day");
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
    await screen.findByLabelText("Maximum emails per sending account in one day");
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
