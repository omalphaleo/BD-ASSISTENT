/**
 * Component tests for the lead page and its small panels (tasks M3-B5 and M3-B6).
 *
 * Needed so the page's facts, the opt-out banner, the owner control, the timeline, the two-step
 * erase and the display of the server's refusals cannot regress unnoticed. The generated API
 * client is faked, so no request is sent, and every record below is synthetic. The three panels
 * built in earlier tasks (flags, notes, contact history) are replaced by stand-ins, because they
 * have their own tests. Permissions stay on the server: every control is shown and a 403 is
 * only displayed.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AssignControl from "@/components/lead/AssignControl";
import EraseAction from "@/components/lead/EraseAction";
import LeadPage from "@/components/lead/LeadPage";
import TimelinePanel from "@/components/lead/TimelinePanel";

const mocks = vi.hoisted(() => ({
  person: vi.fn(),
  timeline: vi.fn(),
  erase: vi.fn(),
  owners: vi.fn(),
  assign: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  getPersonPeoplePersonIdGet: mocks.person,
  getTimelinePeoplePersonIdTimelineGet: mocks.timeline,
  erasePersonPeoplePersonIdErasePost: mocks.erase,
  getAssignableUsersImportsAssignableUsersGet: mocks.owners,
  assignOwnerPeoplePersonIdOwnerPost: mocks.assign,
}));
vi.mock("@/components/lead/FlagsControl", () => ({ default: () => <p>flags stand-in</p> }));
vi.mock("@/components/lead/NotesPanel", () => ({ default: () => <p>notes stand-in</p> }));
vi.mock("@/components/lead/ContactHistoryPanel", () => ({
  default: () => <p>history stand-in</p>,
}));
// The eligibility panel (M3-B7) has its own tests in EligibilityPanel.test.tsx.
vi.mock("@/components/lead/EligibilityPanel", () => ({
  default: () => <p>eligibility stand-in</p>,
}));

const lead = {
  id: "p1",
  first_name: "Jane",
  last_name: "Doe",
  title: "CTO",
  seniority: null,
  department: null,
  city: "Pune",
  state: null,
  country: "India",
  timezone: "Asia/Kolkata",
  source_status: null,
  source_stage: null,
  lists: ["Q4 list"],
  linkedin_url: null,
  owner_id: null,
  owner_email: null,
  company: { id: "c1", name: "Acme", domain: "acme.example" },
  last_contacted_at: "2026-11-20T09:00:00Z",
  replied_at: null,
  email_bounced: false,
  created_at: "2026-11-01T09:00:00Z",
  emails: [
    {
      address: "jane@acme.example",
      type: "work",
      verification_status: "verified",
      is_primary: true,
      is_invalid: false,
    },
  ],
  phones: [{ number: "+15550001", type: "mobile" }],
  social_profiles: [{ network: "linkedin", url: "https://linkedin.example/jane" }],
  opted_out_addresses: [],
};

function ok(data: unknown) {
  return { data, response: { status: 200 } };
}

function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.person.mockResolvedValue(ok(lead));
  mocks.timeline.mockResolvedValue(
    ok({
      items: [
        {
          id: "e1",
          event_type: "flag.set",
          detail: { flag_type: "qualified" },
          actor_id: "u1",
          actor_email: "rep@x.example",
          occurred_at: "2026-11-25T10:00:00Z",
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    }),
  );
  mocks.owners.mockResolvedValue(ok([{ id: "u1", email: "rep@x.example" }]));
});

describe("LeadPage", () => {
  it("shows the name, company link, raw facts and contact details", async () => {
    render(<LeadPage personId="p1" />);

    expect(await screen.findByRole("heading", { name: "Jane Doe" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Acme" })).toHaveAttribute("href", "/companies/c1");
    expect(screen.getByText("No reply")).toBeInTheDocument();
    expect(screen.getByText("Pune, India")).toBeInTheDocument();
    expect(screen.getByText(/jane@acme.example \(work, verified, primary\)/)).toBeInTheDocument();
    expect(screen.getByText("+15550001 (mobile)")).toBeInTheDocument();
    expect(screen.getByText("flags stand-in")).toBeInTheDocument();
    expect(screen.getByText("notes stand-in")).toBeInTheDocument();
    expect(screen.getByText("history stand-in")).toBeInTheDocument();
    expect(screen.getByText("eligibility stand-in")).toBeInTheDocument();
    expect(mocks.person).toHaveBeenCalledWith({ path: { person_id: "p1" } });
  });

  it("shows no banner when no address is opted out", async () => {
    render(<LeadPage personId="p1" />);
    await screen.findByRole("heading", { name: "Jane Doe" });

    expect(screen.queryByText(/must never be contacted/)).toBeNull();
  });

  it("shows the opt-out banner with the opted-out addresses", async () => {
    mocks.person.mockResolvedValue(ok({ ...lead, opted_out_addresses: ["jane@acme.example"] }));
    render(<LeadPage personId="p1" />);

    expect(
      await screen.findByText("Opted out: jane@acme.example must never be contacted."),
    ).toBeInTheDocument();
  });

  it("an unknown lead shows the server's message", async () => {
    mocks.person.mockResolvedValue(failure(404));
    render(<LeadPage personId="p1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("no longer exists");
  });

  it("erasing needs a reason and a second click, then replaces the page with the result", async () => {
    mocks.erase.mockResolvedValue(
      ok({
        id: "r1",
        former_person_id: "p1",
        erased_at: "2026-11-27T10:00:00Z",
        removed_counts: { people: 1, person_emails: 1 },
        opt_outs_added: 1,
      }),
    );
    const user = userEvent.setup();
    render(<LeadPage personId="p1" />);
    await screen.findByRole("heading", { name: "Jane Doe" });

    await user.click(screen.getByRole("button", { name: "Erase this lead…" }));
    expect(mocks.erase).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText(/Reason/), "Request received");
    await user.click(screen.getByRole("button", { name: "Confirm erase" }));

    await waitFor(() =>
      expect(mocks.erase).toHaveBeenCalledWith({
        path: { person_id: "p1" },
        body: { reason: "Request received" },
      }),
    );
    expect(await screen.findByRole("heading", { name: "Lead erased" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Erased the lead and 1 related record. 1 address was added to the opt-out list.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("Jane Doe")).toBeNull();
  });
});

describe("EraseAction", () => {
  it("'Keep this lead' cancels without calling the server", async () => {
    const user = userEvent.setup();
    render(<EraseAction personId="p1" onErased={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: "Erase this lead…" }));
    await user.click(screen.getByRole("button", { name: "Keep this lead" }));

    expect(mocks.erase).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Erase this lead…" })).toBeInTheDocument();
  });

  it("403: the refusal is only displayed; the button was shown to this user anyway", async () => {
    mocks.erase.mockResolvedValue(failure(403));
    const onErased = vi.fn();
    const user = userEvent.setup();
    render(<EraseAction personId="p1" onErased={onErased} />);

    await user.click(screen.getByRole("button", { name: "Erase this lead…" }));
    await user.type(screen.getByLabelText(/Reason/), "x");
    await user.click(screen.getByRole("button", { name: "Confirm erase" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not permitted");
    expect(alert.textContent).not.toMatch(/rep|manager|admin/i);
    expect(onErased).not.toHaveBeenCalled();
  });

  it("422 shows the server's reason message", async () => {
    mocks.erase.mockResolvedValue(failure(422, { detail: "A reason is required." }));
    const user = userEvent.setup();
    render(<EraseAction personId="p1" onErased={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: "Erase this lead…" }));
    await user.click(screen.getByRole("button", { name: "Confirm erase" }));

    expect((await screen.findByRole("alert")).textContent).toContain("A reason is required.");
  });
});

describe("AssignControl", () => {
  it("shows the owner, or Unassigned when there is none", async () => {
    const { rerender } = render(<AssignControl personId="p1" ownerEmail={null} onAssigned={vi.fn()} />);
    expect(screen.getByText("Unassigned")).toBeInTheDocument();

    rerender(<AssignControl personId="p1" ownerEmail="boss@x.example" onAssigned={vi.fn()} />);
    expect(screen.getByText("boss@x.example")).toBeInTheDocument();
  });

  it("assigns the chosen user and tells the page to reload", async () => {
    mocks.assign.mockResolvedValue(ok({ assigned: 1, unchanged: 0 }));
    const onAssigned = vi.fn();
    const user = userEvent.setup();
    render(<AssignControl personId="p1" ownerEmail={null} onAssigned={onAssigned} />);
    await screen.findByRole("option", { name: "rep@x.example" });

    expect(screen.getByRole("button", { name: "Assign" })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");
    await user.click(screen.getByRole("button", { name: "Assign" }));

    await waitFor(() =>
      expect(mocks.assign).toHaveBeenCalledWith({
        path: { person_id: "p1" },
        body: { owner_id: "u1" },
      }),
    );
    expect(await screen.findByText("Assigned 1 lead.")).toBeInTheDocument();
    expect(onAssigned).toHaveBeenCalled();
  });

  it("403 is only displayed and does not reload the page", async () => {
    mocks.assign.mockResolvedValue(failure(403));
    const onAssigned = vi.fn();
    const user = userEvent.setup();
    render(<AssignControl personId="p1" ownerEmail={null} onAssigned={onAssigned} />);
    await screen.findByRole("option", { name: "rep@x.example" });

    await user.selectOptions(screen.getByLabelText("Assign to"), "u1");
    await user.click(screen.getByRole("button", { name: "Assign" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Not permitted");
    expect(onAssigned).not.toHaveBeenCalled();
  });
});

describe("TimelinePanel", () => {
  it("lists the events with the date, a sentence and the actor", async () => {
    render(<TimelinePanel personId="p1" />);

    expect(
      await screen.findByText("25 Nov 2026 · Flag set: Qualified · rep@x.example"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("says nothing happened yet when the timeline is empty", async () => {
    mocks.timeline.mockResolvedValue(ok({ items: [], total: 0, limit: 50, offset: 0 }));
    render(<TimelinePanel personId="p1" />);

    expect(await screen.findByText("Nothing has happened to this lead yet.")).toBeInTheDocument();
  });

  it("Show more loads the next page after the events already shown", async () => {
    const event = (id: string) => ({
      id,
      event_type: "note.added",
      detail: null,
      actor_id: null,
      actor_email: null,
      occurred_at: "2026-11-25T10:00:00Z",
    });
    mocks.timeline
      .mockResolvedValueOnce(ok({ items: [event("a")], total: 2, limit: 50, offset: 0 }))
      .mockResolvedValueOnce(ok({ items: [event("b")], total: 2, limit: 50, offset: 1 }));
    const user = userEvent.setup();
    render(<TimelinePanel personId="p1" />);

    await user.click(await screen.findByRole("button", { name: "Show more" }));

    await waitFor(() => expect(screen.getAllByText(/Note added/)).toHaveLength(2));
    expect(mocks.timeline).toHaveBeenLastCalledWith({
      path: { person_id: "p1" },
      query: { limit: 50, offset: 1 },
    });
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("a refused load shows the message", async () => {
    mocks.timeline.mockResolvedValue(failure(403));
    render(<TimelinePanel personId="p1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("Not permitted");
  });
});
