/**
 * Component tests for the campaign sending panel (task M5-A8).
 *
 * Needed so the confirm step before Start, the result summary, immediate Pause and explicit
 * Resume, every refusal sentence, the estimate warnings (including the unreachable one-week
 * target of D-029), the per-lead status table and the results download cannot regress unnoticed.
 * The generated API client and the signed-in user are faked, so no request is sent. Every row
 * below is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import OperationPanel from "@/components/campaigns/operation/OperationPanel";

const mocks = vi.hoisted(() => ({
  role: { current: "rep" },
  start: vi.fn(),
  pause: vi.fn(),
  resume: vi.fn(),
  estimate: vi.fn(),
  status: vi.fn(),
  list: vi.fn(),
  download: vi.fn(),
  save: vi.fn(),
  mode: vi.fn(),
}));

vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ role: mocks.role.current }),
}));
vi.mock("@/lib/outbox/api", () => ({
  startCampaignCampaignsCampaignIdStartPost: mocks.start,
  pauseCampaignCampaignsCampaignIdPausePost: mocks.pause,
  resumeCampaignCampaignsCampaignIdResumePost: mocks.resume,
  getEstimateCampaignsCampaignIdEstimateGet: mocks.estimate,
  getSendingStatusCampaignsCampaignIdSendingStatusGet: mocks.status,
  listOutboxOutboxGet: mocks.list,
  getSendingModeComplianceSendingModeGet: mocks.mode,
  downloadResultsCampaignsCampaignIdResultsCsvGet: mocks.download,
}));
// The real file save is replaced: it needs a browser download.
vi.mock("@/lib/campaigns/operation/helpers", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/lib/campaigns/operation/helpers")
  >()),
  saveResultsCsv: mocks.save,
}));

const estimate = {
  status: "approved",
  remaining_first_emails: 120,
  daily_capacity: 30,
  first_email_business_days: 4,
  estimated_first_email_end: "2031-03-10",
  estimated_end_date: "2031-03-19",
  target_completion_date: "2031-03-12",
  target_met: false,
  sequence_calendar_days: 9,
  warnings: ["target_not_met", "one_week_target_unreachable"],
  assumptions: ["ignores_other_campaigns_load", "uses_default_time_zone"],
};

const cell = (status: string, reason: string | null = null) => ({
  status,
  when: "2031-03-05T09:04:00Z",
  defer_reason: reason,
});

beforeEach(() => {
  vi.clearAllMocks();
  mocks.role.current = "rep";
  mocks.mode.mockResolvedValue({ data: { real_sending_enabled: false } });
  mocks.estimate.mockResolvedValue({ data: estimate });
  mocks.status.mockResolvedValue({
    data: {
      totals: { sent: 1, deferred: 1, planned: 1 },
      total: 1,
      limit: 50,
      offset: 0,
      items: [
        {
          person_id: "p1",
          name: "Ada Ready",
          title: "CTO",
          company_name: "Acme",
          recipient_address: "ada@acme.example",
          first_email: cell("sent"),
          follow_up_1: cell("deferred", "daily_cap"),
          follow_up_2: null,
        },
      ],
    },
  });
  mocks.list.mockResolvedValue({
    data: { items: [], total: 0, limit: 50, offset: 0 },
  });
});

function panel(status: string, onChanged = vi.fn()) {
  render(
    <OperationPanel campaignId="c1" status={status} onChanged={onChanged} />,
  );
  return onChanged;
}

describe("visibility", () => {
  it("renders nothing before the campaign is approved", () => {
    panel("awaiting_review");
    expect(screen.queryByRole("heading", { name: "Sending" })).toBeNull();
    expect(mocks.estimate).not.toHaveBeenCalled();
  });

  it("shows managers and admins the information but no action buttons", async () => {
    mocks.role.current = "manager";
    panel("running");
    expect(await screen.findByText("Completion estimate")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Schedule Sending" })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Download results (CSV)" }),
    ).toBeInTheDocument();
  });
});

describe("Sending mode wording", () => {
  async function openStartDialog() {
    panel("approved");
    await userEvent.click(screen.getByRole("button", { name: "Schedule Sending" }));
    return screen.getByRole("alertdialog");
  }

  it("real sending on: no test-mode banner and no test Outbox claim", async () => {
    mocks.mode.mockResolvedValue({ data: { real_sending_enabled: true } });
    const dialog = await openStartDialog();
    await waitFor(() => expect(dialog).toHaveTextContent(/sent to the leads/i));
    expect(dialog).not.toHaveTextContent(/test Outbox/i);
    expect(screen.queryByText(/Test mode:/)).not.toBeInTheDocument();
  });

  it("mode unreadable: the dialog and page claim neither on nor off", async () => {
    mocks.mode.mockRejectedValue(new Error("network"));
    const dialog = await openStartDialog();
    await waitFor(() => expect(mocks.mode).toHaveBeenCalled());
    expect(dialog).not.toHaveTextContent(/test Outbox|sent to the leads/i);
    expect(screen.queryByText(/Test mode:/)).not.toBeInTheDocument();
  });

  it("mode null from the server: claims neither", async () => {
    mocks.mode.mockResolvedValue({ data: { real_sending_enabled: null } });
    const dialog = await openStartDialog();
    await waitFor(() => expect(mocks.mode).toHaveBeenCalled());
    expect(dialog).not.toHaveTextContent(/test Outbox|sent to the leads/i);
  });
});

describe("Start", () => {
  it("asks for confirmation first and sends nothing until confirmed", async () => {
    panel("approved");
    await userEvent.click(
      screen.getByRole("button", { name: "Schedule Sending" }),
    );
    expect(screen.getByRole("alertdialog")).toHaveTextContent(
      /cannot be undone/i,
    );
    // The server says real sending is off: the dialog says test Outbox, from the read-only endpoint.
    await waitFor(() =>
      expect(screen.getByRole("alertdialog")).toHaveTextContent(/test Outbox/i),
    );
    expect(mocks.start).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(mocks.start).not.toHaveBeenCalled();
    expect(
      screen.getByRole("button", { name: "Schedule Sending" }),
    ).toBeInTheDocument();
  });

  it("starts after confirmation, shows the result with skipped leads and reloads the page", async () => {
    mocks.start.mockResolvedValue({
      data: {
        status: "running",
        planned_leads: 3,
        created_messages: 9,
        skipped: { no_usable_email: 1 },
      },
    });
    const onChanged = panel("approved");
    await userEvent.click(
      screen.getByRole("button", { name: "Schedule Sending" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Yes, start sending" }),
    );
    // Two status regions now: the test-mode banner and the result notice; the notice is the one named here.
    expect(
      (await screen.findAllByRole("status")).find((el) => !el.textContent?.startsWith("Test mode")),
    ).toHaveTextContent(
      "Sending started: 3 leads sending, 6 follow-ups planned. Skipped: 1 with no usable work email.",
    );
    expect(mocks.start).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("shows a refusal as a plain sentence and keeps the page as it was", async () => {
    mocks.start.mockResolvedValue({
      error: { code: "no_mailbox" },
      response: { status: 409 },
    });
    const onChanged = panel("approved");
    await userEvent.click(
      screen.getByRole("button", { name: "Schedule Sending" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Yes, start sending" }),
    );
    // The estimate warnings are alerts too, so look the sentence up by its text.
    expect(await screen.findByText(/no active mailbox/i)).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });
});

describe("Pause and Resume", () => {
  it("pauses only after the mandatory reason is written (T-253)", async () => {
    mocks.pause.mockResolvedValue({
      data: { status: "paused", held_messages: 5 },
    });
    const onChanged = panel("running");
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(mocks.pause).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Pause campaign" })).toBeDisabled();
    await userEvent.type(
      screen.getByLabelText("Why are you pausing this campaign?"),
      "Wrong offer",
    );
    await userEvent.click(screen.getByRole("button", { name: "Pause campaign" }));
    expect(
      await screen.findByText("Paused: 5 emails are on hold."),
    ).toBeInTheDocument();
    expect(mocks.pause).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { pause_reason: "Wrong offer" },
    });
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("resumes only on an explicit click (D-015)", async () => {
    mocks.resume.mockResolvedValue({
      data: { status: "running", resumed_messages: 4 },
    });
    panel("paused");
    expect(mocks.resume).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect(
      await screen.findByText(/Resumed: 4 emails are planned again from now/),
    ).toBeInTheDocument();
  });

  it("explains a wrong-state refusal", async () => {
    mocks.pause.mockResolvedValue({
      error: { code: "campaign_state" },
      response: { status: 409 },
    });
    panel("running");
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    await userEvent.type(
      screen.getByLabelText("Why are you pausing this campaign?"),
      "Wrong offer",
    );
    await userEvent.click(screen.getByRole("button", { name: "Pause campaign" }));
    expect(
      await screen.findByText(/not in a state that allows this/i),
    ).toBeInTheDocument();
  });
});

describe("estimate and status", () => {
  it("highlights both warnings and always shows the assumptions", async () => {
    panel("approved");
    expect(await screen.findByText("Completion estimate")).toBeInTheDocument();
    const alerts = screen.getAllByRole("alert").map((node) => node.textContent);
    expect(alerts.join(" ")).toMatch(/target completion date cannot be met/i);
    expect(alerts.join(" ")).toMatch(/more than 7 calendar days/);
    expect(
      screen.getByText(/Other campaigns' queued emails are not counted/),
    ).toBeInTheDocument();
    expect(screen.getByText(/default sending time zone/)).toBeInTheDocument();
    // Nothing is queued before the campaign starts, so no per-lead table yet.
    expect(mocks.status).not.toHaveBeenCalled();
  });

  it("shows the totals and each lead's three step cells with the reason a message waits", async () => {
    panel("running");
    expect(await screen.findByText("Ada Ready")).toBeInTheDocument();
    expect(screen.getByText("Sent: 1")).toBeInTheDocument();
    expect(screen.getByText("Deferred: 1")).toHaveClass("badge-warn");
    // Queued (the server's "planned") is neutral: the plain badge, not info.
    expect(screen.getByText("Queued: 1")).toHaveAttribute("class", "badge");
    expect(screen.getByText("Mailbox daily limit")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open in Outbox" }),
    ).toHaveAttribute("href", "/outbox?campaign=c1");
  });
});

describe("results download", () => {
  it("asks for a blob, saves it, and shows a message when saving fails", async () => {
    mocks.download.mockResolvedValue({ data: new Blob(["x"]) });
    mocks.save
      .mockReturnValueOnce(null)
      .mockReturnValueOnce("You are not allowed to download these results.");
    panel("completed");
    const button = await screen.findByRole("button", {
      name: "Download results (CSV)",
    });
    await userEvent.click(button);
    await waitFor(() => expect(mocks.save).toHaveBeenCalledTimes(1));
    expect(mocks.download).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      parseAs: "blob",
    });
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.click(button);
    expect(
      await screen.findByText("You are not allowed to download these results."),
    ).toBeInTheDocument();
  });
});
