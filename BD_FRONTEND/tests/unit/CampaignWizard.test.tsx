/**
 * Component tests for the campaign creation wizard (task M4-B2).
 *
 * Needed so the two steps (leads, then review and submit), the "planned" target date, the
 * exclusion counts and the display of the server's refusals cannot regress unnoticed. The
 * generated API client and the router are faked, so no request is sent, and every row below is
 * synthetic. Rules stay on the server: the screen only shows what it answers. The mailbox
 * picker and its hints for a pending, rejected, revoked or missing mailbox are covered here
 * too (M7-B7).
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CampaignWizard from "@/components/campaigns/CampaignWizard";
import { HANDOFF_KEY, readHandoff, saveHandoff } from "@/lib/campaigns/handoff";

const mocks = vi.hoisted(() => ({
  segments: vi.fn(),
  list: vi.fn(),
  create: vi.fn(),
  submit: vi.fn(),
  push: vi.fn(),
  ownMailboxes: vi.fn(),
  assignMailbox: vi.fn(),
}));

vi.mock("@/lib/campaigns/api", () => ({
  listSegmentsSegmentsGet: mocks.segments,
  // The wizard reads existing campaign names to flag a duplicate before submitting (T-239).
  listCampaignsCampaignsGet: mocks.list,
  createCampaignCampaignsPost: mocks.create,
  submitCampaignCampaignsCampaignIdSubmitPost: mocks.submit,
  listOwnMailboxesSendingOwnMailboxesGet: mocks.ownMailboxes,
  assignCampaignMailboxCampaignsCampaignIdMailboxPut: mocks.assignMailbox,
  // The "customize settings" card loads the global defaults (T-358); a fixed answer is enough.
  getSendingDefaultsCampaignsSendingDefaultsGet: () =>
    Promise.resolve({
      data: {
        global_settings: {
          max_per_day: 30,
          max_per_hour: 8,
          max_people_per_company_per_day: 2,
          send_window_start: "09:00",
          send_window_end: "17:00",
          max_emails_per_contact_30d: 3,
          sequence_day_gaps: "0,3,7",
        },
        global_day_offsets: [0, 3, 10],
      },
    }),
}));

function mailbox(id: string, address: string, displayName: string | null = null) {
  return { id, address, display_name: displayName };
}
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }) }));

function segment(overrides: Record<string, unknown> = {}) {
  return {
    id: "s1",
    name: "US software",
    visibility: "private",
    owner: { id: "u1", email: "rep1@example.com" },
    can_edit: true,
    filters_valid: true,
    filters: {},
    created_at: "2026-11-01T10:00:00Z",
    updated_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

const draft = {
  id: "c1",
  name: "Q1 push",
  status: "draft",
  owner: { id: "u1", email: "rep1@example.com" },
  mailbox_id: null,
  sequence_config: { follow_up_1_business_day: 3, follow_up_2_business_day: 7 },
  target_completion_date: "2999-01-15",
  lead_count: 10,
  eligible_count: 6,
  excluded_count: 4,
  exclusions: [
    { reason: "opted_out", count: 3 },
    { reason: "cooling_off", count: 1 },
  ],
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};

async function fillStepOne(user: ReturnType<typeof userEvent.setup>, name = "  Q1 push ") {
  await user.type(await screen.findByLabelText("Campaign name"), name);
  await user.click(await screen.findByRole("radio", { name: /US software/ }));
}

describe("CampaignWizard", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    Object.values(mocks).forEach((mock) => mock.mockReset());
    mocks.segments.mockResolvedValue({ data: { items: [segment()] } });
    mocks.list.mockResolvedValue({ data: { items: [] } });
    // Default: the rep has no connected mailbox, so existing flows send no mailbox call.
    mocks.ownMailboxes.mockResolvedValue({ data: { items: [] } });
  });

  it("with several mailboxes the rep must choose one; it is assigned to the new draft", async () => {
    mocks.ownMailboxes.mockResolvedValue({
      data: { items: [mailbox("m1", "a@example.com"), mailbox("m2", "b@example.com", "Sales B")] },
    });
    mocks.create.mockResolvedValue({ data: draft });
    mocks.assignMailbox.mockResolvedValue({ data: { campaign_id: "c1", mailbox_id: "m2" } });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    const create = screen.getByRole("button", { name: /Create draft/ });
    await screen.findByLabelText("Send from mailbox");
    expect(create).toBeDisabled(); // two mailboxes and none chosen yet

    await user.selectOptions(screen.getByLabelText("Send from mailbox"), "m2");
    expect(create).toBeEnabled();
    await user.click(create);

    await screen.findByRole("heading", { name: "New campaign: review" });
    expect(mocks.assignMailbox).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { mailbox_id: "m2" },
    });
    expect(screen.getByText("b@example.com")).toBeInTheDocument();
  });

  it("a single mailbox is preselected and assigned without asking", async () => {
    mocks.ownMailboxes.mockResolvedValue({ data: { items: [mailbox("m1", "a@example.com")] } });
    mocks.create.mockResolvedValue({ data: draft });
    mocks.assignMailbox.mockResolvedValue({ data: { campaign_id: "c1", mailbox_id: "m1" } });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    expect(await screen.findByLabelText("Send from mailbox")).toHaveValue("m1");
    await user.click(screen.getByRole("button", { name: /Create draft/ }));
    await screen.findByRole("heading", { name: "New campaign: review" });
    expect(mocks.assignMailbox).toHaveBeenCalledTimes(1);
  });

  it("a refused mailbox keeps the saved draft and says the mailbox was not set", async () => {
    mocks.ownMailboxes.mockResolvedValue({ data: { items: [mailbox("m1", "a@example.com")] } });
    mocks.create.mockResolvedValue({ data: draft });
    mocks.assignMailbox.mockResolvedValue({
      error: { detail: "Choose one of your own active mailboxes" },
      response: { status: 422 },
    });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await screen.findByLabelText("Send from mailbox");
    await user.click(screen.getByRole("button", { name: /Create draft/ }));
    await screen.findByRole("heading", { name: "New campaign: review" });
    expect(screen.getByRole("alert")).toHaveTextContent(/mailbox was not set/);
  });

  /** Fakes the two own-mailboxes calls: the default (approved only) and include_unapproved=true. */
  function offerNone(unapproved: { connection_status: string }[] | "fail") {
    mocks.ownMailboxes.mockImplementation((options?: { query?: { include_unapproved?: boolean } }) => {
      if (!options?.query?.include_unapproved) return Promise.resolve({ data: { items: [] } });
      return unapproved === "fail"
        ? Promise.reject(new Error("network"))
        : Promise.resolve({ data: { items: unapproved } });
    });
  }

  it.each([
    ["pending_approval", /waiting for admin approval/],
    ["rejected", /admin rejected your mailbox/],
    ["revoked", /admin revoked your mailbox/],
    ["not_connected", /no mailbox approved for sending/],
  ])("a %s mailbox gets its own hint with a link to My mailboxes", async (status, text) => {
    offerNone([{ ...mailbox("m1", "a@example.com"), connection_status: status }]);
    render(<CampaignWizard />);
    const note = await screen.findByRole("status");
    expect(note).toHaveTextContent(text);
    expect(screen.getByRole("link", { name: "Go to My mailboxes" })).toHaveAttribute("href", "/mailboxes");
    expect(screen.queryByLabelText("Send from mailbox")).not.toBeInTheDocument();
  });

  it("when the explaining call fails the generic hint is shown and no error appears", async () => {
    offerNone("fail");
    render(<CampaignWizard />);
    expect(await screen.findByText(/no mailbox approved for sending/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("an approved mailbox shows the picker and no hint, and asks for nothing else", async () => {
    mocks.ownMailboxes.mockResolvedValue({
      data: { items: [{ ...mailbox("m1", "a@example.com"), connection_status: "approved" }] },
    });
    render(<CampaignWizard />);
    expect(await screen.findByLabelText("Send from mailbox")).toHaveValue("m1");
    expect(screen.queryByRole("link", { name: "Go to My mailboxes" })).not.toBeInTheDocument();
    expect(mocks.ownMailboxes).toHaveBeenCalledTimes(1); // no include_unapproved call
  });

  it("with no mailbox the rep can still save a draft (the server blocks sending)", async () => {
    offerNone([{ ...mailbox("m1", "a@example.com"), connection_status: "pending_approval" }]);
    mocks.create.mockResolvedValue({ data: draft });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await screen.findByRole("status");
    await fillStepOne(user);
    expect(screen.getByRole("button", { name: /Create draft/ })).toBeEnabled();
  });

  it("a rep with no connected mailbox sees a note and can still save a draft", async () => {
    render(<CampaignWizard />);
    expect(await screen.findByText(/no mailbox approved for sending/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Send from mailbox")).not.toBeInTheDocument();
  });

  it("clicking the Target date box opens the calendar; without showPicker it just works (T-274)", async () => {
    // jsdom has no showPicker, so it is faked on the element to see whether the click calls it.
    const user = userEvent.setup();
    render(<CampaignWizard />);
    const date = await screen.findByLabelText(/Target date/);
    const showPicker = vi.fn();
    Object.defineProperty(date, "showPicker", { value: showPicker, configurable: true });

    await user.click(date);
    expect(showPicker).toHaveBeenCalledTimes(1);

    // An old browser without showPicker: the click is harmless and typing still works.
    Object.defineProperty(date, "showPicker", { value: undefined, configurable: true });
    await user.click(date);
    await user.type(date, "2999-01-15");
    expect(date).toHaveValue("2999-01-15");
  });

  it("keeps Create disabled until a name and a segment are chosen", async () => {
    const user = userEvent.setup();
    render(<CampaignWizard />);
    const create = await screen.findByRole("button", { name: /Create draft/ });
    expect(create).toBeDisabled();

    await user.type(screen.getByLabelText("Campaign name"), "Q1 push");
    expect(create).toBeDisabled();
    await user.click(await screen.findByRole("radio", { name: /US software/ }));
    expect(create).toBeEnabled();
  });

  it("sends the trimmed name, the segment and the target date, then shows the review step", async () => {
    mocks.create.mockResolvedValue({ data: draft });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.type(screen.getByLabelText(/Target date/), "2999-01-15");
    await user.click(screen.getByRole("button", { name: /Create draft/ }));

    await screen.findByRole("heading", { name: "New campaign: review" });
    expect(mocks.create).toHaveBeenCalledWith({
      body: { name: "Q1 push", segment_id: "s1", target_completion_date: "2999-01-15" },
    });
    expect(screen.getByText("Opted out")).toBeInTheDocument();
    expect(screen.getByText("Cooling off")).toBeInTheDocument();
    expect(screen.getByText(/Your own mailbox/)).toBeInTheDocument();
    expect(screen.getByText(/after 3 calendar days, follow-up 2 after 7 calendar days/)).toBeInTheDocument();
    expect(screen.getByText(/planned: the completion estimate arrives with sending/)).toBeInTheDocument();
  });

  it("starts from the Leads page selection: sends the ticked ids only, no segment picker", async () => {
    saveHandoff({ filters: { industries: ["Pharma"] }, personIds: ["p1", "p2"], count: 2 });
    mocks.create.mockResolvedValue({ data: draft });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    expect(await screen.findByText(/selected on the/)).toHaveTextContent("2 leads selected");
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Campaign name"), "Pharma push");
    await user.click(screen.getByRole("button", { name: /Create draft/ }));

    await screen.findByRole("heading", { name: "New campaign: review" });
    expect(mocks.create).toHaveBeenCalledWith({
      body: {
        name: "Pharma push",
        person_ids: ["p1", "p2"],
        target_completion_date: null,
      },
    });
    // Exactly one lead source: no empty filters object next to the ids.
    expect(mocks.create.mock.calls[0][0].body).not.toHaveProperty("filters");
    expect(window.sessionStorage.getItem(HANDOFF_KEY)).toBeNull();
  });

  it("sends only the filters for a select-all hand-off", async () => {
    saveHandoff({ filters: {}, personIds: null, count: 120 });
    mocks.create.mockResolvedValue({ data: draft });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await screen.findByText(/selected on the/);
    await user.type(screen.getByLabelText("Campaign name"), "All");
    await user.click(screen.getByRole("button", { name: /Create draft/ }));

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: { name: "All", filters: {}, target_completion_date: null },
      }),
    );
  });

  it("lets the rep drop the hand-off and choose a saved segment instead", async () => {
    saveHandoff({ filters: {}, personIds: null, count: 5 });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await user.click(await screen.findByRole("button", { name: "Use a saved segment instead" }));

    expect(await screen.findByRole("radio", { name: /US software/ })).toBeInTheDocument();
    expect(readHandoff()).toBeNull();
  });

  it("shows the server's refusal and stays on step 1", async () => {
    mocks.create.mockResolvedValue({
      data: undefined,
      response: { status: 404 },
      error: { detail: "Segment not found" },
    });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.click(screen.getByRole("button", { name: /Create draft/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Segment not found");
    expect(screen.getByRole("heading", { name: "New campaign" })).toBeInTheDocument();
  });

  it("blocks a target date in the past before anything is sent", async () => {
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.type(screen.getByLabelText(/Target date/), "2000-01-01");

    expect(screen.getByRole("alert")).toHaveTextContent("cannot be in the past");
    expect(screen.getByRole("button", { name: /Create draft/ })).toBeDisabled();
  });

  it("submits the draft and goes to the campaign page", async () => {
    mocks.create.mockResolvedValue({ data: draft });
    mocks.submit.mockResolvedValue({ data: { ...draft, status: "generating" } });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.click(screen.getByRole("button", { name: /Create draft/ }));
    await user.click(await screen.findByRole("button", { name: "Submit for drafting" }));

    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/campaigns/c1"));
    expect(mocks.submit).toHaveBeenCalledWith({ path: { campaign_id: "c1" } });
  });

  it("shows a refusal on submit (for example a 403) and does not navigate", async () => {
    mocks.create.mockResolvedValue({ data: draft });
    mocks.submit.mockResolvedValue({ data: undefined, response: { status: 403 }, error: {} });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.click(screen.getByRole("button", { name: /Create draft/ }));
    await user.click(await screen.findByRole("button", { name: "Submit for drafting" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Not permitted");
    expect(mocks.push).not.toHaveBeenCalled();
  });

  it("review step: only Submit for drafting is offered, no Save draft and leave (T-272)", async () => {
    mocks.create.mockResolvedValue({ data: draft });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.click(screen.getByRole("button", { name: /Create draft/ }));

    expect(await screen.findByRole("button", { name: "Submit for drafting" })).toBeInTheDocument();
    expect(screen.queryByText("Save draft and leave")).not.toBeInTheDocument();
  });

  it("disables Submit and explains when no lead is eligible", async () => {
    mocks.create.mockResolvedValue({
      data: { ...draft, eligible_count: 0, excluded_count: 10, lead_count: 10 },
    });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    await fillStepOne(user);
    await user.click(screen.getByRole("button", { name: /Create draft/ }));

    expect(await screen.findByRole("button", { name: "Submit for drafting" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("nothing to draft");
  });

  it("flags a duplicate name (any casing) with a red input, callout and button hint, no suggestion", async () => {
    mocks.list.mockResolvedValue({ data: { items: [{ name: "New Campaign 1" }] } });
    const user = userEvent.setup();
    render(<CampaignWizard />);
    const input = await screen.findByLabelText("Campaign name");
    await user.type(input, "new campaign 1");

    const callout = await screen.findByRole("alert");
    expect(callout).toHaveTextContent("already exists");
    expect(input).toHaveAttribute("aria-invalid", "true");
    // The shared TextField signals the error through aria-invalid and a CSS-module class, so the
    // old global "input-invalid" class is no longer asserted.
    expect(screen.getByRole("button", { name: /Create draft/ })).toBeDisabled();
    expect(screen.getByText(/Fix the duplicate campaign name above/)).toBeInTheDocument();

    // The screen explains the problem only; it does not propose another name.
    expect(screen.queryByRole("button", { name: /^Use "/ })).not.toBeInTheDocument();

    // Typing a unique name clears every error cue at once.
    await user.type(input, " 2");
    expect(input).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByText(/already exists/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Fix the duplicate campaign name above/)).not.toBeInTheDocument();
  });

  it("does not show the required-name error on a fresh form, only after leaving the field", async () => {
    const user = userEvent.setup();
    render(<CampaignWizard />);
    const input = await screen.findByLabelText("Campaign name");
    expect(screen.queryByText("Campaign name is required.")).not.toBeInTheDocument();
    // An empty name gets no extra note beside the disabled button.
    expect(screen.queryByText(/Enter a campaign name/)).not.toBeInTheDocument();

    await user.click(input);
    await user.tab();
    expect(await screen.findByText("Campaign name is required.")).toBeInTheDocument();
  });

  it("points to the Leads page when there are no segments and disables a stale one", async () => {
    mocks.segments.mockResolvedValue({ data: { items: [] } });
    const { unmount } = render(<CampaignWizard />);
    expect(await screen.findByText(/no saved segments yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open leads" })).toHaveAttribute("href", "/leads");
    unmount();

    mocks.segments.mockResolvedValue({
      data: { items: [segment({ id: "s2", name: "Old filters", filters_valid: false })] },
    });
    render(<CampaignWizard />);
    expect(await screen.findByRole("radio", { name: /Old filters/ })).toBeDisabled();
  });
});
