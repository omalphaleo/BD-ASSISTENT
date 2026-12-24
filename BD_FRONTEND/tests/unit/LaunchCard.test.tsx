/**
 * Component tests for the inline Launch / Resume card with the 15-minute start time picker.
 *
 * Needed so the card stays a plain page section (never a pop-up), the slot chips drive the
 * selection and the projected completion, an empty day explains itself and offers the next day,
 * and the chosen slot is what Start and Resume receive. The generated API client is faked, so no
 * request is sent; every value below is synthetic.
 */
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import LaunchCard from "@/components/campaigns/operation/LaunchCard";
import { useCampaignOperation } from "@/lib/campaigns/operation/use-operation";

const mocks = vi.hoisted(() => ({
  slots: vi.fn(),
  own: vi.fn(),
  start: vi.fn(),
  resume: vi.fn(),
  pause: vi.fn(),
  download: vi.fn(),
}));

vi.mock("@/lib/outbox/api", () => ({
  getAvailableSlotsCampaignsAvailableSlotsGet: mocks.slots,
  listOwnMailboxesSendingOwnMailboxesGet: mocks.own,
  startCampaignCampaignsCampaignIdStartPost: mocks.start,
  resumeCampaignCampaignsCampaignIdResumePost: mocks.resume,
  pauseCampaignCampaignsCampaignIdPausePost: mocks.pause,
  downloadResultsCampaignsCampaignIdResultsCsvGet: mocks.download,
}));

const SLOT_0900 = "2031-03-10T03:30:00Z"; // 09:00 India time
const SLOT_0915 = "2031-03-10T03:45:00Z";

const withSlots = {
  slots: [
    {
      start_at: SLOT_0900,
      start_local: "09:00",
      estimated_finish_at: "2031-03-10T03:32:00Z",
    },
    {
      start_at: SLOT_0915,
      start_local: "09:15",
      estimated_finish_at: "2031-03-10T03:47:00Z",
    },
  ],
  timezone: "Asia/Kolkata",
  window_start_local: "09:00",
  window_end_local: "17:00",
  estimated_send_minutes: 2,
  unavailable_reason: null,
  next_available_date: "2031-03-11",
  start_now_available: false,
  start_now_finish_at: null,
};

const noSlots = {
  ...withSlots,
  slots: [],
  unavailable_reason: "This campaign needs 62 min but only 20 min of the sending window remain.",
};

function card(onConfirm = vi.fn(), mode: "start" | "resume" = "start") {
  render(
    <LaunchCard
      mode={mode}
      mailboxId="mb1"
      eligibleCount={3}
      busy={false}
      onConfirm={onConfirm}
      onCancel={vi.fn()}
    />,
  );
  return onConfirm;
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.slots.mockResolvedValue({ data: withSlots });
});

describe("the inline Launch card", () => {
  it("renders as a page section, not a pop-up, with the summary from the server", async () => {
    card();
    expect(screen.getByRole("region", { name: "Launch campaign" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(await screen.findByRole("radio", { name: "09:00" })).toBeInTheDocument();
    const summary = screen.getByLabelText("Schedule summary");
    expect(summary).toHaveTextContent("09:00 – 17:00 (Asia/Kolkata)");
    expect(summary).toHaveTextContent("3 eligible leads");
    expect(summary).toHaveTextContent("~2 min to send");
    expect(mocks.slots).toHaveBeenCalledWith({
      query: expect.objectContaining({ mailbox_id: "mb1", eligible_count: 3 }),
    });
  });

  it("clicking a 15-minute chip selects it and updates the projected completion", async () => {
    card();
    const first = await screen.findByRole("radio", { name: "09:00" });
    const second = screen.getByRole("radio", { name: "09:15" });
    await userEvent.click(first);
    expect(first).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Schedule summary")).toHaveTextContent(/by 09:02/);
    await userEvent.click(second);
    expect(second).toHaveAttribute("aria-checked", "true");
    expect(first).toHaveAttribute("aria-checked", "false");
    expect(screen.getByLabelText("Schedule summary")).toHaveTextContent(/by 09:17/);
  });

  it("an empty day shows the reason and switches to the next available day", async () => {
    mocks.slots.mockResolvedValueOnce({ data: noSlots });
    card();
    expect(await screen.findByText(/only 20 min of the sending window remain/)).toBeVisible();
    expect(screen.queryByRole("radio")).toBeNull();
    mocks.slots.mockResolvedValueOnce({ data: withSlots });
    await userEvent.click(screen.getByRole("button", { name: "Switch to next available day" }));
    await waitFor(() =>
      expect(mocks.slots).toHaveBeenLastCalledWith({
        query: expect.objectContaining({ date: "2031-03-11" }),
      }),
    );
    expect(await screen.findByRole("radio", { name: "09:00" })).toBeInTheDocument();
  });

  it("offers Start now when the server says it fits, and submits null for it", async () => {
    mocks.slots.mockResolvedValue({
      data: { ...withSlots, start_now_available: true, start_now_finish_at: SLOT_0900 },
    });
    const onConfirm = card();
    expect(await screen.findByRole("radio", { name: "Start now" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await userEvent.click(screen.getByRole("button", { name: "Start Sending Now" }));
    expect(onConfirm).toHaveBeenCalledWith(null);
  });

  it("a future day never shows Start now and pre-selects its 09:00 slot (T-373)", async () => {
    // Even if the server said start_now_available for the day, only today may offer it.
    mocks.slots.mockResolvedValue({
      data: { ...withSlots, start_now_available: true, start_now_finish_at: SLOT_0900 },
    });
    const onConfirm = card();
    await screen.findByRole("radio", { name: "Start now" });
    await userEvent.click(screen.getByRole("button", { name: "Next business day" }));
    const first = await screen.findByRole("radio", { name: "09:00" });
    await waitFor(() => expect(screen.queryByRole("radio", { name: "Start now" })).toBeNull());
    expect(first).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("button", { name: "Schedule Sending" }));
    expect(onConfirm).toHaveBeenCalledWith(SLOT_0900);
  });

  it("submits the chosen slot's timestamp, and stays disabled until one is chosen", async () => {
    const onConfirm = card();
    const submit = screen.getByRole("button", { name: "Schedule Sending" });
    await screen.findByRole("radio", { name: "09:15" });
    expect(submit).toBeDisabled(); // nothing chosen and "start now" does not fit
    await userEvent.click(screen.getByRole("radio", { name: "09:15" }));
    expect(submit).toBeEnabled();
    await userEvent.click(submit);
    expect(onConfirm).toHaveBeenCalledWith(SLOT_0915);
  });

  it("the Resume card uses Resume wording", async () => {
    card(vi.fn(), "resume");
    expect(screen.getByRole("region", { name: "Resume campaign" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume Campaign" })).toBeInTheDocument();
    await screen.findByRole("radio", { name: "09:00" });
  });
});

describe("Start and Resume requests", () => {
  it("start sends scheduled_start_at only for a chosen slot", async () => {
    mocks.start.mockResolvedValue({
      data: { status: "running", planned_leads: 1, created_messages: 3, skipped: {} },
    });
    const { result } = renderHook(() =>
      useCampaignOperation({ campaignId: "c1", onChanged: vi.fn() }),
    );
    await act(async () => result.current.start(SLOT_0915));
    expect(mocks.start).toHaveBeenLastCalledWith({
      path: { campaign_id: "c1" },
      body: { scheduled_start_at: SLOT_0915 },
    });
    await act(async () => result.current.start(null));
    expect(mocks.start).toHaveBeenLastCalledWith({ path: { campaign_id: "c1" } });
  });

  it("shows the reason when the campaign stays paused", async () => {
    mocks.resume.mockResolvedValue({
      data: { status: "paused", resumed_messages: 0, reason: "No slot left." },
    });
    const { result } = renderHook(() =>
      useCampaignOperation({ campaignId: "c1", onChanged: vi.fn() }),
    );
    await act(async () => result.current.resume(null));
    expect(result.current.notice).toEqual({ kind: "error", text: "Still paused: No slot left." });
  });

  it("resume sends scheduled_start_at for a chosen slot", async () => {
    mocks.resume.mockResolvedValue({ data: { status: "running", resumed_messages: 3 } });
    const { result } = renderHook(() =>
      useCampaignOperation({ campaignId: "c1", onChanged: vi.fn() }),
    );
    await act(async () => result.current.resume(SLOT_0900));
    expect(mocks.resume).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { scheduled_start_at: SLOT_0900 },
    });
  });
});
