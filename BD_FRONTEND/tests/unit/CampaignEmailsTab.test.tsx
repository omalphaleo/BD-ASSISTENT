/**
 * Component tests for the campaign Emails tab (T-454).
 *
 * Needed so each row keeps linking to the full-page Monitor editor (a real link, deep-linked to the
 * email, with "Back to campaign" returning to this tab) instead of opening a popup. The queue
 * call and next/link are faked; rows are synthetic.
 */
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CampaignEmailsTab from "@/components/campaigns/detail/CampaignEmailsTab";

const mocks = vi.hoisted(() => ({ queue: vi.fn() }));

vi.mock("@/lib/monitor/api", () => ({ getQueueCampaignsCampaignIdQueueGet: mocks.queue }));
// Stand-in for next/link (no router in jsdom): a plain anchor with the same href.
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const row = (overrides: Record<string, unknown>) => ({
  message_id: "m1",
  step: "first_email",
  recipient_name: "Ada Ready",
  recipient_address: "ada@acme.example",
  subject: "Hello Ada",
  status: "held",
  defer_reason: null,
  when: null,
  editable: true,
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
});

describe("CampaignEmailsTab", () => {
  it("Edit and View are links to the full-page editor for that email, with a Back target of this tab", async () => {
    mocks.queue.mockResolvedValue({
      data: {
        total: 2,
        items: [row({}), row({ message_id: "m2", recipient_name: "Bob Sent", editable: false, status: "sent" })],
      },
    });
    render(<CampaignEmailsTab campaignId="c1" />);

    const edit = await screen.findByRole("link", { name: "Edit" });
    expect(edit).toHaveAttribute("href", "/campaigns/c1/monitor?inspect=m1&from=campaign-emails");
    expect(screen.getByRole("link", { name: "View" })).toHaveAttribute(
      "href",
      "/campaigns/c1/monitor?inspect=m2&from=campaign-emails",
    );
    // No popup any more.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
