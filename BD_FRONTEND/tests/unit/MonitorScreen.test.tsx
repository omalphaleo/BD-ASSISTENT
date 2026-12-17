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
  review: vi.fn(),
  submit: vi.fn(),
  reject: vi.fn(),
  approveItem: vi.fn(),
  finalize: vi.fn(),
  rejectItem: vi.fn(),
  inspect: vi.fn(),
  saveSections: vi.fn(),
}));

vi.mock("@/lib/monitor/api", () => ({
  getMonitorCampaignsCampaignIdMonitorGet: mocks.monitor,
  getQueueCampaignsCampaignIdQueueGet: mocks.queue,
  getActivityCampaignsCampaignIdActivityGet: mocks.activity,
  pauseCampaignCampaignsCampaignIdPausePost: mocks.pause,
  resumeCampaignCampaignsCampaignIdResumePost: mocks.resume,
  approveChangesCampaignsCampaignIdApproveChangesPost: mocks.approve,
  getPauseReviewCampaignsCampaignIdPauseReviewGet: mocks.review,
  submitChangesCampaignsCampaignIdPauseReviewSubmitPost: mocks.submit,
  rejectChangesCampaignsCampaignIdRejectChangesPost: mocks.reject,
  approveChangeCampaignsCampaignIdPauseReviewChangesChangeIdApprovePost: mocks.approveItem,
  adminFinalizeChangesCampaignsCampaignIdPauseReviewAdminFinalizePost: mocks.finalize,
  rejectChangeCampaignsCampaignIdPauseReviewChangesChangeIdRejectPost: mocks.rejectItem,
  getMessageCampaignsCampaignIdMessagesMessageIdGet: vi.fn(),
  inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet: mocks.inspect,
  editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch: mocks.saveSections,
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
          id: "audit:1",
          at: "2026-12-07T10:01:00Z",
          group: "sending",
          kind: "campaign_paused",
          title: "Campaign paused",
          actor_name: "Rep One",
          details: { held_messages: 90 },
          backfilled: false,
          action: "campaign_paused",
          actor_email: "rep@example.test",
          detail: "Campaign paused",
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
  mocks.review.mockResolvedValue({
    data: {
      campaign_status: "running",
      session: null,
      changes: [],
      unchanged: [],
      can_submit: false,
      can_approve: false,
      can_reject: false,
    },
  });
  mocks.submit.mockResolvedValue({ data: { status: "pending_admin_approval" } });
  mocks.reject.mockResolvedValue({ data: { status: "paused" } });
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
      screen.queryByRole("button", { name: /^Approve/ }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Queued / Remaining").nextSibling,
    ).toHaveTextContent("90");
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "10",
    );
  });

  it("Pause asks for a mandatory reason, then calls the server and reloads", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("running", { can_pause: true }));
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Pause campaign" }),
    );
    // Nothing is sent until a reason is written (T-253).
    // The header button has the same name, so take the confirm button from inside the dialog.
    const confirm = within(screen.getByRole("dialog")).getByRole("button", {
      name: "Pause campaign",
    });
    expect(confirm).toBeDisabled();
    expect(mocks.pause).not.toHaveBeenCalled();
    await userEvent.type(
      screen.getByLabelText("Why are you pausing this campaign?"),
      "  Wrong offer  ",
    );
    await userEvent.click(confirm);
    await waitFor(() => expect(mocks.pause).toHaveBeenCalledTimes(1));
    expect(mocks.pause).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { pause_reason: "Wrong offer" },
    });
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
      "Waiting for admin approval",
    );
  });

  /** A review with one edited email whose item has the given decision. */
  function reviewOf(
    itemStatus: string,
    overrides: Record<string, unknown> = {},
    sessionStatus = "submitted",
    campaignStatus = "pending_admin_approval",
  ) {
    return {
      data: {
        campaign_status: campaignStatus,
        session: {
          id: "s1",
          status: sessionStatus,
          pause_reason: "Wrong offer",
          paused_by_email: "rep@example.test",
          paused_at: "2026-12-10T08:00:00Z",
          overall_change_note: "Reworded",
          submitted_by_email: "rep@example.test",
          submitted_at: "2026-12-10T09:00:00Z",
          reviewed_by_email: null,
          reviewed_at: null,
          admin_feedback: null,
        },
        changes: [
          {
            id: "c1",
            kind: "email_edit",
            lead_label: "Riyas A, Consyst",
            step: 2,
            message_id: "m1",
            recipient_address: "riyas@consyst.biz",
            sections: [{ name: "opening", before: "Old", after: "New" }],
            removed_steps: [],
            change_reason: "Off-brand",
            changed_by_email: "rep@example.test",
            changed_at: "2026-12-10T08:30:00Z",
            status: itemStatus,
            admin_feedback: null,
            reviewed_by_email: null,
            reviewed_at: null,
          },
        ],
        unchanged: [],
        can_submit: false,
        can_approve: true,
        can_reject: true,
        admin_flow: false,
        can_admin_finalize: false,
        ...overrides,
      },
    };
  }

  it("the review is a tab of the job queue; the header has no Approve button", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf("pending_admin_approval", { can_approve: true }),
    );
    mocks.review.mockResolvedValue(reviewOf("pending"));
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(<MonitorScreen campaignId="c1" />);
    // No standalone card and no header button: the strip links to the tab.
    expect(
      screen.queryByRole("button", { name: /^Approve/ }),
    ).not.toBeInTheDocument();
    expect(
      await screen.findByRole("tab", { name: /Pending Approval\s*1/ }),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Review 1 pending change →" }),
    );
    expect(
      screen.getByRole("tab", { name: /Pending Approval/ }),
    ).toHaveAttribute("aria-selected", "true");
    // The click also smooth-scrolls the page down to the job queue.
    expect(scroll).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
    // Choosing another tab leaves the Pending Approval view.
    await userEvent.click(screen.getByRole("tab", { name: "All" }));
    expect(
      screen.queryByRole("button", { name: /^Approve/ }),
    ).not.toBeInTheDocument();
  });

  it("an admin approves one item from its card, which calls the per-item endpoint", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf("pending_admin_approval", { can_approve: true }),
    );
    mocks.review.mockResolvedValue(reviewOf("pending"));
    mocks.approveItem.mockResolvedValue({ data: { status: "paused" } });
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Review 1 pending change →" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Approve change for Riyas A, Consyst" }),
    );
    await waitFor(() =>
      expect(mocks.approveItem).toHaveBeenCalledWith({
        path: { campaign_id: "c1", change_id: "c1" },
      }),
    );
    expect(mocks.approve).not.toHaveBeenCalled(); // not the campaign-wide endpoint
  });

  it("after approval the pending count drops to 0, items move to Approved Changes and the banner is green", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("paused", { can_resume: true }));
    mocks.review.mockResolvedValue(
      reviewOf(
        "approved",
        { can_approve: false, can_reject: false },
        "approved",
        "paused",
      ),
    );
    render(<MonitorScreen campaignId="c1" />);
    expect(
      await screen.findByRole("tab", { name: /Pending Approval\s*0/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: /Approved Changes\s*1/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/All pause changes approved\. Ready to resume campaign\./),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Review \d+ pending/ }),
    ).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "View approved changes" }),
    );
    expect(
      screen.getByRole("tab", { name: /Approved Changes/ }),
    ).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Riyas A, Consyst")).toBeInTheDocument();
  });

  it("an admin finalizes their own edits in one call and lands on Approved Changes", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("paused", { can_edit: true }));
    mocks.review.mockResolvedValueOnce(
      reviewOf(
        "pending",
        {
          can_submit: false,
          can_approve: false,
          can_reject: false,
          admin_flow: true,
          can_admin_finalize: true,
        },
        "open",
        "paused",
      ),
    );
    // After the finalize call the server reports the item approved.
    mocks.review.mockResolvedValue(
      reviewOf("approved", { can_approve: false, can_reject: false }, "approved", "paused"),
    );
    mocks.finalize.mockResolvedValue({ data: { status: "paused" } });
    render(<MonitorScreen campaignId="c1" />);
    expect(
      await screen.findByRole("tab", { name: /Admin Changes\s*1/ }),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Review 1 change to finalize →" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Approve & Finalize Changes" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Approve & Finalize" }));
    await waitFor(() => expect(mocks.finalize).toHaveBeenCalledTimes(1));
    expect(mocks.finalize).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { overall_change_note: null },
    });
    // The item left the pending tab and the Approved Changes tab is now open.
    expect(
      await screen.findByRole("tab", { name: /Approved Changes/ }),
    ).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Riyas A, Consyst")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
  });

  it("approving the last pending item of a rep's submission switches to Approved Changes", async () => {
    mocks.monitor.mockResolvedValue(
      monitorOf("pending_admin_approval", { can_approve: true }),
    );
    mocks.review.mockResolvedValueOnce(reviewOf("pending"));
    mocks.review.mockResolvedValue(
      reviewOf("approved", { can_approve: false, can_reject: false }, "approved", "paused"),
    );
    mocks.approveItem.mockResolvedValue({ data: { status: "paused" } });
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Review 1 pending change →" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Approve change for Riyas A, Consyst" }),
    );
    expect(
      await screen.findByRole("tab", { name: /Approved Changes/ }),
    ).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Approved")).toBeInTheDocument(); // the green badge
  });

  it("Inspect / Edit opens the editor and scrolls up to it", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("paused", { can_edit: true }));
    mocks.inspect.mockResolvedValue({ data: { sequence_id: "s1", recipient_name: "Ada Test", recipient_address: "ada@example.test", company_name: "Acme", campaign_status: "paused", steps: [] } });
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Inspect / Edit" }),
    );
    expect(mocks.inspect).toHaveBeenCalled();
    expect(scroll).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
  });

  it("Submit All for Approval asks for the note, then toasts and explains the next step", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("paused", { can_edit: true }));
    mocks.review.mockResolvedValueOnce(
      reviewOf("pending", { can_submit: true, can_approve: false, can_reject: false }, "open", "paused"),
    );
    // After the submit the server says: submitted, campaign waiting for approval.
    mocks.review.mockResolvedValue(
      reviewOf("pending", { can_approve: false, can_reject: false }, "submitted", "pending_admin_approval"),
    );
    mocks.submit.mockResolvedValue({ data: { status: "pending_admin_approval" } });
    Element.prototype.scrollIntoView = vi.fn();
    render(<MonitorScreen campaignId="c1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Review 1 pending change →" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Submit All for Approval" }),
    );
    // A modal opens with the cursor already in the required note field.
    const note = screen.getByLabelText("Overall Change Note (required)");
    expect(note).toHaveFocus();
    await userEvent.type(note, "Fixed the opening");
    await userEvent.click(screen.getByRole("button", { name: "Submit to Admin" }));

    expect(
      await screen.findByText("Changes submitted for Admin approval"),
    ).toBeInTheDocument();
    expect(mocks.submit).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { overall_change_note: "Fixed the opening" },
    });
    expect(
      await screen.findByText(
        "Submitted to Admin. Once approved, you can resume the campaign.",
      ),
    ).toBeInTheDocument();
  });

  it("saving in the editor shows a toast, closes it and opens Pending Approval", async () => {
    mocks.monitor.mockResolvedValue(monitorOf("paused", { can_edit: true }));
    const inspectView = {
      sequence_id: "s1",
      recipient_name: "Ada Test",
      recipient_address: "ada@example.test",
      company_name: "Acme",
      campaign_status: "paused",
      steps: [
        {
          step: 1,
          message_id: "m1",
          status: "held",
          sent_at: null,
          editable: true,
          email: {
            step: 1,
            subject: "Hello",
            body: "Body",
            ai_sections: { body: "Body" },
            validation_status: "passed",
            checks: [],
            has_history: false,
          },
        },
      ],
    };
    mocks.inspect.mockResolvedValue({ data: inspectView });
    mocks.saveSections.mockResolvedValue({ data: inspectView });
    // After the save the server lists the edit as pending.
    mocks.review
      .mockResolvedValueOnce(reviewOf("pending", {}, "open", "paused"))
      .mockResolvedValue(reviewOf("pending", {}, "open", "paused"));
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(<MonitorScreen campaignId="c1" />);

    await userEvent.click(
      await screen.findByRole("button", { name: "Inspect / Edit" }),
    );
    const box = await screen.findByLabelText(/Body/);
    await userEvent.clear(box);
    await userEvent.type(box, "New text");
    await userEvent.type(screen.getByLabelText(/Reason for edit/), "Typo");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByText("Changes saved and added to Pending Approval"),
    ).toBeInTheDocument();
    // The editor is closed and the Pending Approval tab is open and scrolled to.
    expect(
      screen.queryByRole("button", { name: "Save changes" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: /Pending Approval/ }),
    ).toHaveAttribute("aria-selected", "true");
    expect(scroll).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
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
    expect(screen.getByText(/by Rep One/)).toBeInTheDocument();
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
