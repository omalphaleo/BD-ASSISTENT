/**
 * Tests of the monitor's inspect editor: step tabs with badges, header data, read-only sent step,
 * editable held step saved through the sections endpoint.
 *
 * Needed because the editor must look and behave like Draft Review while honouring the server's
 * `editable` flag. The generated API is replaced by mocks; the data is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import InspectEditor from "@/components/monitor/InspectEditor";

const mocks = vi.hoisted(() => ({
  inspect: vi.fn(),
  save: vi.fn(),
  assist: vi.fn(),
  remove: vi.fn(),
}));

// Stands in for the generated client so no network is used.
vi.mock("@/lib/monitor/api", () => ({
  inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet: mocks.inspect,
  editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch: mocks.save,
  assistMessageCampaignsCampaignIdMessagesMessageIdAiAssistPost: mocks.assist,
  removeLeadCampaignsCampaignIdMessagesMessageIdRemoveLeadPost: mocks.remove,
}));
// The review screen's own API door is only imported for its default AI call; keep it inert.
vi.mock("@/lib/review/api", () => ({
  assistEmailSequencesSequenceIdEmailsStepAiAssistPost: vi.fn(),
}));

function email(step: number, status = "passed") {
  return {
    step,
    subject: step === 1 ? "Hello Subject" : null,
    body: `Body of step ${step}`,
    ai_sections: step === 1 ? { subject: "Hello Subject", opening: "Opening one" } : { body: "x" },
    validation_status: status,
    checks: [],
    has_history: false,
  };
}

function view(overrides: Record<string, unknown> = {}) {
  return {
    sequence_id: "s1",
    recipient_name: "Riyas A",
    recipient_address: "riyas@consyst.biz",
    company_name: "Consyst",
    campaign_status: "paused",
    steps: [
      {
        step: 1,
        message_id: "m1",
        status: "sent",
        sent_at: "2026-12-07T08:00:00Z",
        editable: false,
        email: email(1),
      },
      { step: 2, message_id: "m2", status: "held", sent_at: null, editable: true, email: email(2) },
      {
        step: 3,
        message_id: "m3",
        status: "held",
        sent_at: null,
        editable: true,
        email: email(3, "warning"),
      },
    ],
    ...overrides,
  };
}

describe("InspectEditor", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset());
    mocks.inspect.mockResolvedValue({ data: view() });
  });

  it("shows the lead, a tab per step with its badge, and opens the step that was clicked", async () => {
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={vi.fn()} />);

    expect(await screen.findByText(/To Riyas A \(riyas@consyst.biz\) · Consyst/)).toBeInTheDocument();
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      "First email Sent",
      "Follow-up 1 Paused",
      "Follow-up 2 Needs attention",
    ]);
    expect(screen.getByRole("tab", { name: /Follow-up 1/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("a sent step is read-only and shows when it was sent", async () => {
    render(<InspectEditor campaignId="c1" messageId="m1" onClose={vi.fn()} onSaved={vi.fn()} />);

    expect(await screen.findByText(/Sent .*A sent email cannot be changed/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("saving an unsent step sends only the changed sections and tells the monitor", async () => {
    mocks.save.mockResolvedValue({ data: view({ campaign_status: "pending_admin_approval" }) });
    const onSaved = vi.fn();
    const user = userEvent.setup();
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={onSaved} />);

    const box = await screen.findByLabelText(/Body/);
    await user.clear(box);
    await user.type(box, "New text");
    await user.type(screen.getByLabelText(/Reason for edit/), "Typo in the body");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(mocks.save).toHaveBeenCalledWith({
        path: { campaign_id: "c1", message_id: "m2" },
        body: { ai_sections: { body: "New text" }, change_reason: "Typo in the body" },
      }),
    );
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("asks for the reason only while editing, directly above Save changes", async () => {
    const user = userEvent.setup();
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={vi.fn()} />);

    const box = await screen.findByLabelText(/Body/);
    expect(screen.queryByLabelText(/Reason for edit/)).not.toBeInTheDocument(); // nothing edited
    await user.type(box, " more");
    const reason = screen.getByLabelText(/Reason for edit/);
    const save = screen.getByRole("button", { name: "Save changes" });
    // The label sits above its field, and the field precedes the Save button in the page.
    expect(
      reason.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(reason.previousElementSibling?.tagName).toBe("LABEL");
  });

  it("a refused save shows a fixed message and does not tell the monitor", async () => {
    mocks.save.mockResolvedValue({
      error: { code: "message_not_editable" },
      response: { status: 409 },
    });
    const onSaved = vi.fn();
    const user = userEvent.setup();
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={onSaved} />);

    await user.type(await screen.findByLabelText(/Body/), " more");
    await user.type(screen.getByLabelText(/Reason for edit/), "Typo");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Only an unsent, paused email can be edited.",
    );
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("Remove lead asks for confirmation, then calls the server and tells the monitor", async () => {
    mocks.inspect.mockResolvedValue({ data: view({ can_remove: true, remove_block_reason: null }) });
    mocks.remove.mockResolvedValue({ data: { status: "paused", removed_messages: 3 } });
    const onRemoved = vi.fn();
    const user = userEvent.setup();
    render(
      <InspectEditor
        campaignId="c1"
        messageId="m2"
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onRemoved={onRemoved}
      />,
    );

    await user.click(await screen.findByRole("button", { name: "Remove lead" }));
    expect(mocks.remove).not.toHaveBeenCalled(); // nothing happens before the confirmation
    // The deletion reason is mandatory: the confirm button stays disabled until it is written.
    expect(screen.getByRole("button", { name: "Yes, remove lead" })).toBeDisabled();
    await user.type(screen.getByLabelText(/Reason for deletion/), "Asked us to stop");
    await user.click(screen.getByRole("button", { name: "Yes, remove lead" }));

    await waitFor(() =>
      expect(mocks.remove).toHaveBeenCalledWith({
        path: { campaign_id: "c1", message_id: "m2" },
        body: { change_reason: "Asked us to stop" },
      }),
    );
    expect(onRemoved).toHaveBeenCalledTimes(1);
  });

  it("Keep lead cancels the confirmation without calling the server", async () => {
    mocks.inspect.mockResolvedValue({ data: view({ can_remove: true, remove_block_reason: null }) });
    const user = userEvent.setup();
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={vi.fn()} />);

    await user.click(await screen.findByRole("button", { name: "Remove lead" }));
    await user.click(screen.getByRole("button", { name: "Keep lead" }));

    expect(mocks.remove).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Remove lead" })).toBeEnabled();
  });

  it("once an email was sent the button is disabled and says why", async () => {
    mocks.inspect.mockResolvedValue({
      data: view({
        can_remove: false,
        remove_block_reason: "An email to this lead was already sent, so the lead cannot be removed.",
      }),
    });
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "Remove lead" })).toBeDisabled();
    expect(screen.getByText(/already sent, so the lead cannot be removed/)).toBeInTheDocument();
  });

  it("a viewer who may not control the campaign sees no Remove button", async () => {
    render(<InspectEditor campaignId="c1" messageId="m2" onClose={vi.fn()} onSaved={vi.fn()} />);
    // The header line; the email card repeats "To Riyas A" in its own label, so match the full line.
    await screen.findByText(/To Riyas A \(riyas@consyst.biz\) · Consyst/);
    expect(
      screen.queryByRole("button", { name: "Remove lead" }),
    ).not.toBeInTheDocument();
  });

  it("a refused removal shows the server's reason and keeps the editor open", async () => {
    mocks.inspect.mockResolvedValue({ data: view({ can_remove: true, remove_block_reason: null }) });
    mocks.remove.mockResolvedValue({
      error: { code: "lead_already_contacted" },
      response: { status: 409 },
    });
    const onRemoved = vi.fn();
    const user = userEvent.setup();
    render(
      <InspectEditor
        campaignId="c1"
        messageId="m2"
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onRemoved={onRemoved}
      />,
    );
    await user.click(await screen.findByRole("button", { name: "Remove lead" }));
    await user.type(screen.getByLabelText(/Reason for deletion/), "Asked us to stop");
    await user.click(screen.getByRole("button", { name: "Yes, remove lead" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/already sent/);
    expect(onRemoved).not.toHaveBeenCalled();
  });
});
