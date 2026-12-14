/**
 * Tests of the pause review: the word diff, the Pending Approval tab content, the summary strip
 * and the mandatory-note dialogs.
 *
 * Needed so the admin's view of a paused campaign's changes cannot regress: additions green and
 * deletions struck through, only changed items, each edit beside its reason, removals with their
 * reason, and no decision button unless the server allowed it (T-253). Data is synthetic and
 * nothing talks to the network.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import DiffText from "@/components/monitor/DiffText";
import PauseReviewPanel from "@/components/monitor/PauseReviewPanel";
import PauseSummaryStrip from "@/components/monitor/PauseSummaryStrip";
import { diffWords } from "@/lib/monitor/diff";
import type { PauseReviewResponse } from "@/lib/monitor/api";

describe("diffWords", () => {
  it("marks only the changed words and keeps the rest as unchanged", () => {
    expect(diffWords("Hello big world", "Hello small world")).toEqual([
      { kind: "same", text: "Hello " },
      { kind: "del", text: "big" },
      { kind: "add", text: "small" },
      { kind: "same", text: " world" },
    ]);
  });

  it("joining the unchanged and added segments restores the new text exactly", () => {
    const after = "A sharper opening line.";
    const segments = diffWords("An old opening line.", after);
    const rebuilt = segments
      .filter((s) => s.kind !== "del")
      .map((s) => s.text)
      .join("");
    expect(rebuilt).toBe(after);
  });

  it("identical text is a single unchanged segment and empty text has none", () => {
    expect(diffWords("same text", "same text")).toEqual([
      { kind: "same", text: "same text" },
    ]);
    expect(diffWords("", "")).toEqual([]);
  });

  it("a pure addition and a pure deletion are reported as such", () => {
    expect(diffWords("", "new")).toEqual([{ kind: "add", text: "new" }]);
    expect(diffWords("old", "")).toEqual([{ kind: "del", text: "old" }]);
  });
});

describe("DiffText", () => {
  it("renders additions as <ins> and deletions as <del>, as text not HTML", () => {
    const { container } = render(
      <DiffText before="Hi <b>there</b>" after="Hi friend" />,
    );
    expect(container.querySelector("ins")).toHaveTextContent("friend");
    expect(container.querySelector("del")).toHaveTextContent("<b>there</b>");
    expect(container.querySelector("b")).toBeNull(); // never injected as markup
  });
});

function review(overrides: Partial<PauseReviewResponse> = {}): PauseReviewResponse {
  return {
    campaign_status: "pending_admin_approval",
    session: {
      id: "s1",
      status: "submitted",
      pause_reason: "Wrong offer in the emails",
      paused_by_email: "rep@example.test",
      paused_at: "2026-12-10T08:00:00Z",
      overall_change_note: "Reworded the opening and dropped one lead",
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
        message_id: "m2",
        recipient_address: "riyas@consyst.biz",
        sections: [{ name: "opening", before: "Old opening", after: "New opening" }],
        removed_steps: [],
        change_reason: "Opening was off-brand",
        changed_by_email: "rep@example.test",
        changed_at: "2026-12-10T08:30:00Z",
        status: "pending",
        admin_feedback: null,
        reviewed_by_email: null,
        reviewed_at: null,
      },
      {
        id: "c2",
        kind: "lead_removed",
        lead_label: "Sam B, Acme",
        step: null,
        message_id: null,
        recipient_address: "sam@acme.test",
        sections: [],
        removed_steps: [1, 2, 3],
        change_reason: "Asked us to stop",
        changed_by_email: "rep@example.test",
        changed_at: "2026-12-10T08:40:00Z",
        status: "pending",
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
  };
}

function renderPanel(
  data: PauseReviewResponse,
  handlers: Partial<Record<string, unknown>> = {},
  view: "pending" | "approved" = "pending",
) {
  const props = {
    review: data,
    view,
    busy: false,
    canEdit: true,
    showUnchanged: false,
    onToggleUnchanged: vi.fn(),
    onInspect: vi.fn(),
    onSubmit: vi.fn(),
    onApprove: vi.fn(),
    onReject: vi.fn(),
    onFinalize: vi.fn(),
    onApproveItem: vi.fn(),
    onRejectItem: vi.fn(),
    ...handlers,
  };
  render(<PauseReviewPanel {...props} />);
  return props;
}

describe("PauseReviewPanel (Pending Approval tab)", () => {
  it("lists each changed item with recipient, step badge, diff and the rep's reason", () => {
    renderPanel(review());
    expect(screen.getByText("Riyas A, Consyst")).toBeInTheDocument();
    expect(screen.getByText("Follow-up 1")).toBeInTheDocument(); // step badge
    expect(screen.getByText("Reason for edit")).toBeInTheDocument();
    expect(screen.getByText("Opening was off-brand")).toBeInTheDocument();
    const removed = screen.getByText("Sam B, Acme").closest("article")!;
    expect(within(removed).getByText("Removed Lead")).toBeInTheDocument();
    expect(within(removed).getByText("Reason for removal")).toBeInTheDocument();
    expect(within(removed).getByText("Asked us to stop")).toBeInTheDocument();
    expect(within(removed).queryByRole("button", { name: /^Inspect/ })).toBeNull(); // no email left
    expect(within(removed).queryByRole("button", { name: "Sam B, Acme" })).toBeNull(); // not a link
  });

  it("Inspect / Edit opens the editor of that email's queue row", async () => {
    const props = renderPanel(review());
    await userEvent.click(screen.getByRole("button", { name: "Inspect / Edit" }));
    expect(props.onInspect).toHaveBeenCalledWith("m2");
  });

  it("offers Inspect instead of Inspect / Edit when the viewer may not edit", () => {
    render(
      <PauseReviewPanel
        review={review()}
        view="pending"
        busy={false}
        canEdit={false}
        showUnchanged={false}
        onToggleUnchanged={vi.fn()}
        onInspect={vi.fn()}
        onSubmit={vi.fn()}
        onApprove={vi.fn()}
        onReject={vi.fn()}
        onFinalize={vi.fn()}
        onApproveItem={vi.fn()}
        onRejectItem={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: "Inspect / Edit" })).toBeNull();
    // A viewer who cannot edit can still open the email to read it.
    expect(screen.getByRole("button", { name: "Inspect" })).toBeInTheDocument();
  });

  it("an admin approves in one click and rejects only with written feedback", async () => {
    const props = renderPanel(review());
    await userEvent.click(screen.getByRole("button", { name: "Approve All" }));
    expect(props.onApprove).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Reject All" }));
    const send = screen.getByRole("button", { name: "Send back" });
    expect(send).toBeDisabled(); // blank feedback cannot be sent
    await userEvent.type(screen.getByLabelText("Feedback for the rep"), "Opening is off-brand");
    await userEvent.click(send);
    expect(props.onReject).toHaveBeenCalledWith("Opening is off-brand");
  });

  it("shows no decision buttons unless the server allowed them", () => {
    renderPanel(review({ can_approve: false, can_reject: false }));
    expect(screen.queryByRole("button", { name: "Approve All" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject All" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Approve change/ })).toBeNull();
  });

  it("the rep submits only with an overall note", async () => {
    const props = renderPanel(
      review({
        campaign_status: "paused",
        can_submit: true,
        can_approve: false,
        can_reject: false,
        session: { ...review().session!, status: "open", overall_change_note: null },
      }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit All for Approval" }));
    const send = screen.getByRole("button", { name: "Submit to Admin" });
    expect(send).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Overall Change Note (required)"), "  Fixed it  ");
    await userEvent.click(send);
    expect(props.onSubmit).toHaveBeenCalledWith("Fixed it"); // trimmed
  });

  it("lists unchanged emails only when the toggle is on", () => {
    renderPanel(review({ unchanged: [{ lead_label: "Kim C, Initech", step: 1 }] }));
    expect(screen.queryByText(/Kim C, Initech/)).toBeNull();
  });

  it("says so when nothing is pending", () => {
    renderPanel(review({ changes: [], can_approve: false, can_reject: false }));
    expect(screen.getByText(/Nothing has been edited or removed/)).toBeInTheDocument();
  });
});

describe("PauseSummaryStrip", () => {
  it("shows the pause reason, overall note and a link that opens the Pending Approval tab", async () => {
    const onReview = vi.fn();
    render(<PauseSummaryStrip review={review()} onReview={onReview} onViewApproved={vi.fn()} />);
    expect(screen.getByText("Wrong offer in the emails")).toBeInTheDocument();
    expect(
      screen.getByText("Reworded the opening and dropped one lead"),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Review 2 pending changes →" }),
    );
    expect(onReview).toHaveBeenCalledTimes(1);
  });

  it("shows the admin's rejection feedback as its own callout", () => {
    render(
      <PauseSummaryStrip
        review={review({
          campaign_status: "paused",
          session: {
            ...review().session!,
            status: "rejected",
            admin_feedback: "Opening is off-brand",
            reviewed_by_email: "admin@example.test",
            reviewed_at: "2026-12-10T10:00:00Z",
          },
        })}
        onReview={vi.fn()}
        onViewApproved={vi.fn()}
      />,
    );
    expect(screen.getByText("Sent back by an admin")).toBeInTheDocument();
    expect(screen.getByText("Opening is off-brand")).toBeInTheDocument();
  });

  it("renders nothing without a session, and nothing for an old approval on a running campaign", () => {
    const none = render(
      <PauseSummaryStrip review={review({ session: null, changes: [] })} onReview={vi.fn()}
        onViewApproved={vi.fn()} />,
    );
    expect(none.container).toBeEmptyDOMElement();
    none.unmount();
    const old = render(
      <PauseSummaryStrip
        review={review({
          campaign_status: "running",
          session: { ...review().session!, status: "approved" },
        })}
        onReview={vi.fn()}
        onViewApproved={vi.fn()}
      />,
    );
    expect(old.container).toBeEmptyDOMElement();
  });
});

function decided(status: string, feedback: string | null = null) {
  return {
    status,
    admin_feedback: feedback,
    reviewed_by_email: "admin@example.test",
    reviewed_at: "2026-12-10T10:00:00Z",
  };
}

describe("per-item decisions (T-367)", () => {
  it("each pending card shows a Pending badge and its own Approve and Reject buttons", async () => {
    const props = renderPanel(review());
    const card = screen.getByText("Riyas A, Consyst").closest("article")!;
    expect(within(card).getByText("Pending")).toBeInTheDocument();
    await userEvent.click(
      within(card).getByRole("button", { name: "Approve change for Riyas A, Consyst" }),
    );
    expect(props.onApproveItem).toHaveBeenCalledWith("c1");
  });

  it("rejecting one item needs written feedback and names only that item", async () => {
    const props = renderPanel(review());
    await userEvent.click(
      screen.getByRole("button", { name: "Reject change for Sam B, Acme" }),
    );
    const send = screen.getByRole("button", { name: "Send back" });
    expect(send).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Feedback for the rep"), "Please keep him");
    await userEvent.click(send);
    expect(props.onRejectItem).toHaveBeenCalledWith("c2", "Please keep him");
    expect(props.onReject).not.toHaveBeenCalled();
  });

  it("the pending view hides approved items; a rejected one shows its feedback and no buttons", () => {
    const base = review();
    renderPanel(
      review({
        changes: [
          { ...base.changes[0], ...decided("approved") },
          { ...base.changes[1], ...decided("rejected", "Keep him") },
        ],
      }),
    );
    expect(screen.queryByText("Riyas A, Consyst")).toBeNull(); // approved: not pending any more
    const card = screen.getByText("Sam B, Acme").closest("article")!;
    expect(within(card).getByText("Rejected")).toBeInTheDocument();
    expect(within(card).getByText("Keep him")).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /^Approve change/ })).toBeNull();
  });

  it("the approved view lists only approved items, read-only with a green badge", () => {
    const base = review();
    renderPanel(
      review({
        changes: [
          { ...base.changes[0], ...decided("approved") },
          { ...base.changes[1], ...decided("pending") },
        ],
      }),
      {},
      "approved",
    );
    const card = screen.getByText("Riyas A, Consyst").closest("article")!;
    expect(within(card).getByText("Approved")).toBeInTheDocument();
    expect(within(card).getByText("Approved by an admin")).toBeInTheDocument();
    expect(screen.queryByText("Sam B, Acme")).toBeNull();
    // No decisions and no bulk buttons; only the cards' own Inspect / Edit is left.
    expect(
      screen.queryByRole("button", { name: /Approve|Reject|Submit/ }),
    ).toBeNull();
  });

  it("with everything approved the pending view says nothing is waiting", () => {
    const base = review();
    renderPanel(
      review({
        can_approve: false,
        can_reject: false,
        changes: base.changes.map((c) => ({ ...c, ...decided("approved") })),
      }),
    );
    expect(screen.getByText("Nothing is waiting for approval.")).toBeInTheDocument();
  });
});

describe("PauseSummaryStrip after approval (T-367)", () => {
  const approvedReview = () => {
    const base = review();
    return review({
      campaign_status: "paused",
      can_approve: false,
      can_reject: false,
      session: {
        ...base.session!,
        status: "approved",
        reviewed_by_email: "admin@example.test",
        reviewed_at: "2026-12-10T10:00:00Z",
      },
      changes: base.changes.map((c) => ({ ...c, ...decided("approved") })),
    });
  };

  it("turns green, says the rep can resume and offers View approved changes", async () => {
    const onViewApproved = vi.fn();
    render(
      <PauseSummaryStrip
        review={approvedReview()}
        onReview={vi.fn()}
        onViewApproved={onViewApproved}
      />,
    );
    expect(
      screen.getByText(/All pause changes approved\. Ready to resume campaign\./),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Review \d+ pending/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "View approved changes" }));
    expect(onViewApproved).toHaveBeenCalledTimes(1);
  });

  it("counts only the changes that are not approved yet", () => {
    const base = review();
    render(
      <PauseSummaryStrip
        review={review({
          changes: [{ ...base.changes[0], ...decided("approved") }, base.changes[1]],
        })}
        onReview={vi.fn()}
        onViewApproved={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Review 1 pending change →" }),
    ).toBeInTheDocument();
  });
});

describe("admin flow (T-368)", () => {
  const adminReview = () =>
    review({
      campaign_status: "paused",
      can_submit: false,
      can_approve: false,
      can_reject: false,
      admin_flow: true,
      can_admin_finalize: true,
      session: { ...review().session!, status: "open", overall_change_note: null },
    });

  it("offers only Approve & Finalize Changes: no submit, no approve or reject controls", () => {
    renderPanel(adminReview());
    expect(
      screen.getByRole("button", { name: "Approve & Finalize Changes" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit All for Approval" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Approve (All|change)/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Reject/ })).toBeNull();
  });

  it("finalizes in one step with an optional note", async () => {
    const props = renderPanel(adminReview());
    await userEvent.click(screen.getByRole("button", { name: "Approve & Finalize Changes" }));
    // The note is optional: the confirm button is enabled while the box is empty.
    const confirm = screen.getByRole("button", { name: "Approve & Finalize" });
    expect(confirm).toBeEnabled();
    await userEvent.type(screen.getByLabelText("Overall change note (optional)"), " Tidied ");
    await userEvent.click(confirm);
    expect(props.onFinalize).toHaveBeenCalledWith("Tidied");
  });

  it("finalizes with no note at all", async () => {
    const props = renderPanel(adminReview());
    await userEvent.click(screen.getByRole("button", { name: "Approve & Finalize Changes" }));
    await userEvent.click(screen.getByRole("button", { name: "Approve & Finalize" }));
    expect(props.onFinalize).toHaveBeenCalledWith("");
  });

  it("the strip says there are changes to finalize", () => {
    render(<PauseSummaryStrip review={adminReview()} onReview={vi.fn()} onViewApproved={vi.fn()} />);
    expect(
      screen.getByRole("button", { name: "Review 2 changes to finalize →" }),
    ).toBeInTheDocument();
  });
});

describe("clickable change cards (T-370)", () => {
  it("shows the lead's address and opens that exact email from the name", async () => {
    const props = renderPanel(review());
    expect(screen.getByText("riyas@consyst.biz")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Riyas A, Consyst" }));
    expect(props.onInspect).toHaveBeenCalledWith("m2");
  });

  it("an approved card can still be opened (read-only for a viewer who cannot edit)", async () => {
    const base = review();
    const props = renderPanel(
      review({ changes: [{ ...base.changes[0], ...decided("approved") }] }),
      {},
      "approved",
    );
    await userEvent.click(screen.getByRole("button", { name: "Inspect / Edit" }));
    expect(props.onInspect).toHaveBeenCalledWith("m2");
  });

  it("the review link in the strip uses the primary button style", () => {
    render(<PauseSummaryStrip review={review()} onReview={vi.fn()} onViewApproved={vi.fn()} />);
    const link = screen.getByRole("button", { name: /Review 2 pending changes/ });
    expect(link).toHaveClass("button");
    expect(link).not.toHaveClass("button-secondary");
  });
});
