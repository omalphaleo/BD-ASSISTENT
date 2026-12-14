/**
 * Component tests of the campaign execution monitor screen.
 *
 * Needed so the control bar (which buttons are enabled, the admin approval gate), the progress
 * counters, the job queue tabs and the activity log cannot regress unnoticed. The generated API
 * client is faked, so no request is sent. Every row below is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MonitorScreen from "@/components/monitor/MonitorScreen";

const mocks = vi.hoisted(() => ({
  monitor: vi.fn(),
  queue: vi.fn(),
  activity: vi.fn(),
  pause: vi.fn(),
  resume: vi.fn(),
  approve: vi.fn(),
}));

vi.mock("@/lib/monitor/api", () => ({
  getMonitorCampaignsCampaignIdMonitorGet: mocks.monitor,
  getQueueCampaignsCampaignIdQueueGet: mocks.queue,
  getActivityCampaignsCampaignIdActivityGet: mocks.activity,
  pauseCampaignCampaignsCampaignIdPausePost: mocks.pause,
  resumeCampaignCampaignsCampaignIdResumePost: mocks.resume,
  approveChangesCampaignsCampaignIdApproveChangesPost: mocks.approve,
  getMessageCampaignsCampaignIdMessagesMessageIdGet: vi.fn(),
  inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet: vi.fn(),
  editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch: vi.fn(),
  assistMessageCampaignsCampaignIdMessagesMessageIdAiAssistPost: vi.fn(),
  editMessageCampaignsCampaignIdMessagesMessageIdPatch: vi.fn(),
}));

const NO_ACTIONS = {
  can_pause: false,
  can_edit: false,
  can_approve: false,
  can_resume: false,
};

function monitorOf(
  status: string,
  actions: Partial<typeof NO_ACTIONS>,
  extra: Record<string, unknown> = {},
) {
  return {
    data: {
      campaign_id: "c1",
      name: "Q1 push",
      status,
      counts: {
        total: 100,
        sent: 10,
        queued: 90,
        held: 0,
        failed: 0,
        cancelled: 0,
      },
      next_send_at: null,
      server_now: "2026-12-07T10:00:00Z",
      send_gap_min_seconds: 25,
      send_gap_max_seconds: 30,
      actions: { ...NO_ACTIONS, ...actions },
      ...extra,
    },
  };
}

const row = {
  message_id: "m1",
  step: "first_email",
  recipient_name: "Ada Test",
  recipient_address: "ada@example.test",
  subject: "Hello Ada",
  status: "held",
  defer_reason: null,
  when: "2026-12-07T10:05:00Z",
  editable: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.queue.mockResolvedValue({ data: { total: 1, items: [row] } });
  mocks.activity.mockResolvedValue({
    data: {
      items: [
        {
          at: "2026-12-07T10:01:00Z",
          action: "campaign.paused",
          actor_email: "rep@example.test",
          detail: "90 emails held",
        },
      ],
    },
  });
  mocks.pause.mockResolvedValue({
    data: { status: "paused", held_messages: 90 },
  });
  mocks.resume.mockResolvedValue({
    data: { status: "running", resumed_messages: 90 },
  });
  mocks.approve.mockResolvedValue({ data: { status: "paused" } });
});

describe("MonitorScreen", () => {
  it("running: shows the badge, countdown, counters and an enabled Pause only", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf(
        "running",
        { can_pause: true },
        { next_send_at: "2026-12-07T10:00:22Z" },
      ),
    );
    render(<MonitorScreen campaignId="c1" />);

    // The loading skeleton is also role="status", so wait for the badge text, not just any status.
    expect(await screen.findByText("Running", { selector: ".monitor-status" })).toHaveAttribute(
      "role",
      "status",
    );
    expect(screen.getByText(/Next email sending in \d+s/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Pause campaign" }),
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Edit unsent emails" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Resume campaign" }),
    ).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: "Approve changes" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Queued / Remaining").nextSibling,
    ).toHaveTextContent("90");
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "10",
    );
  });

  it("Pause is one click: it calls the server and reloads", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("running", { can_pause: true }));
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Pause campaign" }),
    );
    await waitFor(() => expect(mocks.pause).toHaveBeenCalledTimes(1));
    // The notice text; the activity log also lists "Campaign paused", so match the full sentence.
    expect(
      await screen.findByText(/Campaign paused\. The remaining emails/),
    ).toBeInTheDocument();
  });

  it("pending approval: Resume stays disabled and the rep sees the gate banner", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("pending_admin_approval", {}));
    render(<MonitorScreen campaignId="c1" />);
    expect(
      await screen.findByText(/Resume stays disabled until an admin approves/),
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Resume campaign" }),
    ).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Pending admin approval",
    );
  });

  it("an admin sees Approve changes only when the server allows it, and can press it", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf("pending_admin_approval", { can_approve: true }),
    );
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Approve changes" }),
    );
    await waitFor(() => expect(mocks.approve).toHaveBeenCalledTimes(1));
  });

  it("paused and approved: Edit and Resume are enabled, Pause is not", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf("paused", { can_edit: true, can_resume: true }),
    );
    render(<MonitorScreen campaignId="c1" />);
    expect(
      await screen.findByRole("button", { name: "Resume campaign" }),
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Edit unsent emails" }),
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Pause campaign" }),
    ).toBeDisabled();
  });

  it("queue tabs ask the server for that filter and the row offers Inspect / Edit", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf("paused", { can_edit: true, can_resume: true }),
    );
    render(<MonitorScreen campaignId="c1" />);
    expect(await screen.findByText("ada@example.test")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Inspect / Edit" }),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Failed" }));
    await waitFor(() =>
      expect(mocks.queue).toHaveBeenLastCalledWith(
        expect.objectContaining({
          query: expect.objectContaining({ status: "failed" }),
        }),
      ),
    );
  });

  it("the activity log lists who did what", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("paused", { can_resume: true }));
    render(<MonitorScreen campaignId="c1" />);
    expect(await screen.findByText("Campaign paused")).toBeInTheDocument();
    expect(screen.getByText(/by rep@example.test/)).toBeInTheDocument();
  });

  it("a due scheduled email shows Sending, and its row turns Sent after the next refresh", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("running", { can_pause: true }));
    const due = {
      ...row,
      status: "scheduled",
      editable: false,
      when: "2026-12-07T09:59:50Z",
    };
    mocks.queue.mockResolvedValue({ data: { total: 1, items: [due] } });
    render(<MonitorScreen campaignId="c1" />);
    const table = () => within(screen.getByRole("table"));
    await screen.findByRole("table");
    expect(await table().findByText("Sending")).toBeInTheDocument();
    expect(table().queryByText("Queued")).not.toBeInTheDocument();

    // The sender finished: the next poll returns the same email as sent.
    mocks.queue.mockResolvedValue({
      data: { total: 1, items: [{ ...due, status: "sent" }] },
    });
    expect(
      await table().findByText("Sent", {}, { timeout: 4000 }),
    ).toBeInTheDocument();
  });

  it("a scheduled email that is not due yet still reads Queued", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("running", { can_pause: true }));
    const later = {
      ...row,
      status: "scheduled",
      editable: false,
      when: "2026-12-07T10:05:00Z",
    };
    mocks.queue.mockResolvedValue({ data: { total: 1, items: [later] } });
    render(<MonitorScreen campaignId="c1" />);
    await screen.findByRole("table");
    expect(
      within(screen.getByRole("table")).getByText("Queued"),
    ).toBeInTheDocument();
  });

  it("a refused monitor read shows a fixed message instead of the page", async () => {
    mocks.monitor.mockResolvedValue({ error: {}, response: { status: 404 } });
    render(<MonitorScreen campaignId="c1" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("not found");
  });
});
