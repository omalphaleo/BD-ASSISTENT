/**
 * Component tests for the Outbox list and the email detail screen (task M5-A8).
 *
 * Needed so the queue table, the defer reason, the "would be blocked in real mode" badge, the
 * filters kept in the address bar and, above all, the sandboxed-iframe contract (the email HTML
 * is never injected into the page) cannot regress unnoticed. The generated API client and the
 * router are faked, so no request is sent. Every row below is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import OutboxDetail from "@/components/outbox/OutboxDetail";
import OutboxList from "@/components/outbox/OutboxList";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  detail: vi.fn(),
  campaigns: vi.fn(),
  replace: vi.fn(),
  sendingMode: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace }),
}));
vi.mock("@/lib/outbox/api", () => ({
  listOutboxOutboxGet: mocks.list,
  getOutboxMessageOutboxMessageIdGet: mocks.detail,
  listCampaignsCampaignsGet: mocks.campaigns,
  // Read by the test-mode banner (T-253); real sending on = no banner.
  getSendingModeComplianceSendingModeGet: mocks.sendingMode,
}));

/** The calls that load the table page (limit 50); the status tabs make extra calls with limit 1. */
const pageCalls = () => mocks.list.mock.calls.filter((call) => call[0].query.limit === 50);

const item = (overrides: Record<string, unknown>) => ({
  message_id: "m1",
  campaign_id: "c1",
  campaign_name: "Q1 push",
  step: "first_email",
  status: "sent",
  recipient_address: "ada@acme.example",
  recipient_name: "Ada Ready",
  subject: "Hello Ada",
  planned_for: "2031-03-05T09:00:00Z",
  scheduled_for: "2031-03-05T09:00:00Z",
  sent_at: "2031-03-05T09:04:00Z",
  defer_reason: null,
  attempts: 1,
  next_retry_at: null,
  has_copy: true,
  would_be_blocked_in_real_mode: false,
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  mocks.sendingMode.mockResolvedValue({ data: { real_sending_enabled: true } });
  mocks.campaigns.mockResolvedValue({
    data: { items: [{ id: "c1", name: "Q1 push" }] },
  });
});

describe("OutboxList", () => {
  it("shows queue rows with status, defer reason, badge and a Preview button only for sent copies", async () => {
    mocks.list.mockResolvedValue({
      data: {
        items: [
          item({}),
          item({
            message_id: "m2",
            recipient_name: "Bob Busy",
            recipient_address: "bob@acme.example",
            step: "follow_up_1",
            status: "deferred",
            defer_reason: "daily_cap",
            sent_at: null,
            has_copy: false,
            would_be_blocked_in_real_mode: true,
          }),
        ],
        total: 2,
        limit: 50,
        offset: 0,
      },
    });
    render(<OutboxList filters={{ page: 0 }} />);
    expect(
      await screen.findByText("Ada Ready", { selector: "span" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Sent", { selector: "span.badge" })).toHaveClass("badge-ok");
    expect(screen.getByText("Deferred", { selector: "span.badge" })).toHaveClass("badge-warn");
    expect(screen.getByText("Mailbox daily limit")).toBeInTheDocument();
    expect(
      screen.getByText("Would be blocked in real mode"),
    ).toBeInTheDocument();
    // Only the sent copy has a preview button (it opens the right-hand preview, T-253).
    const previews = screen.getAllByRole("button", { name: /^Preview email to/ });
    expect(previews).toHaveLength(1);
    expect(previews[0]).toHaveAccessibleName("Preview email to Ada Ready");
  });

  it("asks the server with the filters it was given", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [], total: 0, limit: 50, offset: 0 },
    });
    render(
      <OutboxList filters={{ campaign: "c1", status: "held", page: 2 }} />,
    );
    await waitFor(() => expect(pageCalls().length).toBeGreaterThan(0));
    expect(pageCalls()[0][0].query).toMatchObject({
      campaign_id: "c1",
      status: "held",
      limit: 50,
      offset: 100,
    });
    expect(
      await screen.findByText("No messages match these filters."),
    ).toBeInTheDocument();
  });

  it("keeps a changed filter in the address bar and goes back to the first page", async () => {
    mocks.list.mockResolvedValue({
      data: { items: [], total: 0, limit: 50, offset: 0 },
    });
    render(<OutboxList filters={{ campaign: "c1", page: 3 }} />);
    await screen.findByText("No messages match these filters.");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "failed");
    expect(mocks.replace).toHaveBeenCalledWith(
      "/outbox?campaign=c1&status=failed",
    );
  });

  it("reloads on Refresh and shows a refusal as a message", async () => {
    mocks.list.mockResolvedValue({ error: {}, response: { status: 403 } });
    render(<OutboxList filters={{ page: 0 }} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/not allowed/i);
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(pageCalls()).toHaveLength(2));
  });
});

describe("OutboxDetail", () => {
  it("shows the email in a sandboxed iframe and never injects the HTML into the page", async () => {
    mocks.detail.mockResolvedValue({
      data: {
        ...item({}),
        html_body:
          '<p>Hello</p><script>window.hacked = true</script><b id="injected">x</b>',
        text_body: "Hello plain",
        headers: { "X-Match-Token": "abc" },
        internet_message_id: "<m1@acme.example>",
      },
    });
    const { container } = render(<OutboxDetail messageId="m1" />);
    const frame = await screen.findByTitle("Email as the recipient sees it");
    // Scripts, forms and popups stay off; only same-origin is allowed, so the page can read the height (T-457).
    expect(frame).toHaveAttribute("sandbox", "allow-same-origin");
    expect(frame.getAttribute("srcdoc")).toContain("<p>Hello</p>");
    // Nothing of the email body is part of the page itself.
    expect(container.querySelector("#injected")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    // T-455: the page shows only the recipient's view, no plain-text copy and no headers table
    // (the API still returns them).
    expect(screen.queryByText("Plain text")).not.toBeInTheDocument();
    expect(screen.queryByText("Headers")).not.toBeInTheDocument();
    expect(screen.queryByText("Hello plain")).not.toBeInTheDocument();
    expect(screen.queryByText("<m1@acme.example>")).not.toBeInTheDocument();
    expect(screen.queryByText("X-Match-Token")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "As the recipient sees it" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the Outbox" })).toHaveAttribute("href", "/outbox");
  });

  it("says so when the email was not sent yet (409)", async () => {
    mocks.detail.mockResolvedValue({ error: {}, response: { status: 409 } });
    render(<OutboxDetail messageId="m2" />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /not been sent yet/i,
    );
    expect(
      screen.getByRole("link", { name: "Back to the Outbox" }),
    ).toHaveAttribute("href", "/outbox");
  });
});
