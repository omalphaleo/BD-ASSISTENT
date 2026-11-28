/**
 * Component test for the lead page's eligibility refresh (task M3-B7).
 *
 * Needed so the eligibility panel cannot go stale: flags such as Qualified block contact, so
 * setting one must make the panel ask the server again. The page, the real flags control and the
 * real eligibility panel are rendered together with the generated API client faked (no request is
 * sent); the other panels are stand-ins because they have their own tests. All data is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";

import LeadPage from "@/components/lead/LeadPage";

const mocks = vi.hoisted(() => ({
  person: vi.fn(),
  eligibility: vi.fn(),
  listFlags: vi.fn(),
  setFlag: vi.fn(),
  clearFlag: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  getPersonPeoplePersonIdGet: mocks.person,
  getEligibilityPeoplePersonIdEligibilityGet: mocks.eligibility,
  listFlagsPeoplePersonIdFlagsGet: mocks.listFlags,
  setFlagPeoplePersonIdFlagsPost: mocks.setFlag,
  clearFlagPeoplePersonIdFlagsFlagTypeDelete: mocks.clearFlag,
}));
vi.mock("@/components/lead/AssignControl", () => ({ default: () => <p>assign stand-in</p> }));
vi.mock("@/components/lead/NotesPanel", () => ({ default: () => <p>notes stand-in</p> }));
vi.mock("@/components/lead/ContactHistoryPanel", () => ({
  default: () => <p>history stand-in</p>,
}));
vi.mock("@/components/lead/TimelinePanel", () => ({ default: () => <p>timeline stand-in</p> }));
vi.mock("@/components/lead/EraseAction", () => ({ default: () => <p>erase stand-in</p> }));

const lead = {
  id: "p1",
  first_name: "Jane",
  last_name: "Doe",
  title: null,
  seniority: null,
  department: null,
  city: null,
  state: null,
  country: null,
  timezone: null,
  source_status: null,
  source_stage: null,
  lists: [],
  linkedin_url: null,
  owner_id: null,
  owner_email: null,
  company: null,
  last_contacted_at: null,
  replied_at: null,
  email_bounced: false,
  created_at: "2026-11-01T09:00:00Z",
  emails: [],
  phones: [],
  social_profiles: [],
  opted_out_addresses: [],
};

function ok(data: unknown) {
  return { data, response: { status: 200 } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.person.mockResolvedValue(ok(lead));
  mocks.listFlags.mockResolvedValue(ok({ items: [] }));
});

it("setting the Qualified flag makes the eligibility panel ask the server again", async () => {
  // First answer: eligible. After the flag is set the server reports the blocking reason.
  mocks.eligibility
    .mockResolvedValueOnce(ok({ eligible: true, reasons: [], warnings: [] }))
    .mockResolvedValue(ok({ eligible: false, reasons: ["qualified_or_handed_off"], warnings: [] }));
  mocks.setFlag.mockResolvedValue(
    ok({
      items: [{ flag_type: "qualified", set_by: null, set_at: "2026-11-29T10:00:00Z" }],
    }),
  );
  const user = userEvent.setup();
  render(<LeadPage personId="p1" />);
  expect(await screen.findByText("May be contacted.")).toBeInTheDocument();
  expect(mocks.eligibility).toHaveBeenCalledTimes(1);

  await user.click(await screen.findByRole("checkbox", { name: /Qualified/ }));

  await waitFor(() => expect(mocks.eligibility).toHaveBeenCalledTimes(2));
  expect(await screen.findByText("Not eligible to be contacted:")).toBeInTheDocument();
  expect(screen.queryByText("May be contacted.")).toBeNull();
});
