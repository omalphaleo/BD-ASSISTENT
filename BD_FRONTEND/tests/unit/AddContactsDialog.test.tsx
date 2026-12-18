/**
 * Component tests for the Add contact button and dialog on the campaign Contacts tab (T-467, T-203).
 *
 * Needed so the button shows only when the page allows it (a draft the viewer owns), the dialog
 * sends the ticked ids to the new add route, disables leads already in the campaign or ineligible,
 * confirms with a toast that lists the skipped reasons, and shows a refusal (409) inside the
 * dialog without closing it. The generated client and the toast are faked; leads are synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AddContactsDialog from "@/components/campaigns/detail/AddContactsDialog";
import CampaignContactsTab from "@/components/campaigns/detail/CampaignContactsTab";

const mocks = vi.hoisted(() => ({
  members: vi.fn(),
  search: vi.fn(),
  add: vi.fn(),
  toast: vi.fn(),
}));

vi.mock("@/lib/campaigns/api", () => ({
  listCampaignLeadsCampaignsCampaignIdLeadsGet: mocks.members,
  searchLeadsSearchLeadsPost: mocks.search,
  addCampaignLeadsCampaignsCampaignIdLeadsPost: mocks.add,
}));
vi.mock("@/components/ui/Toast", () => ({ useToast: () => mocks.toast }));
// Stand-in for next/link (no router in jsdom); the Contacts table links each row to its lead.
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const row = (id: string, first: string, overrides: Record<string, unknown> = {}) => ({
  person_id: id,
  first_name: first,
  last_name: "Lead",
  title: "CFO",
  company: { name: "Acme" },
  primary_email: { address: `${first.toLowerCase()}@acme.example` },
  ineligible_reasons: [],
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  // The campaign already holds "p-member".
  mocks.members.mockResolvedValue({ data: { items: [{ person_id: "p-member" }], total: 1 } });
  mocks.search.mockResolvedValue({
    data: {
      total: 3,
      items: [
        row("p-new", "Nina"),
        row("p-member", "Mark"),
        row("p-out", "Olga", { ineligible_reasons: ["opted_out"] }),
      ],
    },
  });
});

describe("Add contact button", () => {
  it("shows for a draft campaign the viewer may edit and is absent otherwise", async () => {
    mocks.members.mockResolvedValue({ data: { items: [], total: 0 } });
    const { rerender } = render(<CampaignContactsTab campaignId="c1" canAdd />);
    expect(await screen.findByRole("button", { name: "Add contact" })).toBeInTheDocument();

    rerender(<CampaignContactsTab campaignId="c1" canAdd={false} />);
    expect(screen.queryByRole("button", { name: "Add contact" })).not.toBeInTheDocument();
  });
});

describe("AddContactsDialog", () => {
  it("disables members and ineligible leads, and sends the ticked ids", async () => {
    mocks.add.mockResolvedValue({
      data: {
        added: [{ person_id: "p-new" }],
        skipped: [{ person_id: "p-x", reason: "cooling_off" }],
      },
    });
    const onAdded = vi.fn();
    const onClose = vi.fn();
    render(<AddContactsDialog campaignId="c1" onClose={onClose} onAdded={onAdded} />);

    const nina = await screen.findByRole("checkbox", { name: "Select Nina Lead" });
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Select Mark Lead" })).toBeDisabled());
    expect(screen.getByText("Already in this campaign")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select Olga Lead" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add 0 contacts" })).toBeDisabled();

    await userEvent.click(nina);
    await userEvent.click(screen.getByRole("button", { name: "Add 1 contact" }));

    expect(mocks.add).toHaveBeenCalledWith({
      path: { campaign_id: "c1" },
      body: { person_ids: ["p-new"] },
    });
    expect(mocks.toast).toHaveBeenCalledWith(expect.stringContaining("1 contact added"), "success");
    expect(mocks.toast.mock.calls[0][0]).toMatch(/1 skipped: .*\(1\)/);
    expect(onAdded).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("past the draft stage shows the drafted-right-away line, and not for a draft", async () => {
    const { rerender } = render(
      <AddContactsDialog campaignId="c1" onClose={vi.fn()} onAdded={vi.fn()} draftedRightAway />,
    );
    expect(
      await screen.findByText(/New contacts are drafted right away\. The campaign shows Generating/),
    ).toBeInTheDocument();

    rerender(<AddContactsDialog campaignId="c1" onClose={vi.fn()} onAdded={vi.fn()} />);
    expect(screen.queryByText(/drafted right away/)).not.toBeInTheDocument();
  });

  it("shows the server's refusal inside the dialog and stays open (409)", async () => {
    mocks.add.mockResolvedValue({
      error: { detail: "All leads are already approved, so contacts can no longer be added." },
      response: { status: 409 },
    });
    const onClose = vi.fn();
    render(<AddContactsDialog campaignId="c1" onClose={onClose} onAdded={vi.fn()} />);

    await userEvent.click(await screen.findByRole("checkbox", { name: "Select Nina Lead" }));
    await userEvent.click(screen.getByRole("button", { name: "Add 1 contact" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "All leads are already approved, so contacts can no longer be added.",
    );
    expect(onClose).not.toHaveBeenCalled();
    expect(mocks.toast).not.toHaveBeenCalled();
  });
});
