/**
 * Component tests for the reply detail screen (task M6-B6).
 *
 * Needed so the escaped thread, the confirmation-guarded "Mark handled" and relabel actions, the
 * server's failure codes, the read-only note and the disabled "Open in Outlook" cannot regress
 * unnoticed. The generated API client is faked, so no request is sent; all data is synthetic.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ReplyDetail from "@/components/replies/ReplyDetail";

const mocks = vi.hoisted(() => ({ get: vi.fn(), handled: vi.fn(), label: vi.fn() }));

vi.mock("@/lib/replies/api", () => ({
  getReplyRepliesReplyIdGet: mocks.get,
  markReplyHandledRepliesReplyIdHandledPost: mocks.handled,
  labelReplyRepliesReplyIdLabelPost: mocks.label,
}));

function detail(overrides: Record<string, unknown> = {}) {
  return {
    reply_id: "r1",
    campaign_id: "c1",
    campaign_name: "Q1 push",
    lead_name: "Jane Doe",
    from_address: "jane@example.com",
    subject: "Re: Hello",
    category: "interested",
    method: "ai",
    confidence: 0.82,
    received_at: "2031-03-10T04:00:00Z",
    handled_at: null,
    needs_attention: false,
    is_simulated: false,
    can_act: true,
    thread: [
      {
        direction: "outbound",
        subject: "Hello",
        text_body: "Hi Jane, quick question.",
        occurred_at: "2031-03-09T04:00:00Z",
        is_selected: false,
      },
      {
        direction: "inbound",
        subject: "Re: Hello",
        text_body: "<script>alert(1)</script>\nSure, call me.",
        occurred_at: "2031-03-10T04:00:00Z",
        is_selected: true,
      },
    ],
    ...overrides,
  };
}

describe("ReplyDetail", () => {
  beforeEach(() => {
    mocks.get.mockReset();
    mocks.handled.mockReset();
    mocks.label.mockReset();
  });

  it("shows the thread as escaped text with category, confidence, method and a campaign link", async () => {
    mocks.get.mockResolvedValue({ data: detail() });
    const { container } = render(<ReplyDetail replyId="r1" />);

    expect(await screen.findByText(/Sure, call me\./)).toBeInTheDocument();
    // The markup in the reply text is displayed, never turned into an element.
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByText("Our email")).toBeInTheDocument();
    expect(screen.getByText(/Confidence 82%/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Q1 push" })).toHaveAttribute("href", "/campaigns/c1");
    expect(screen.getByRole("button", { name: "Open in Outlook" })).toBeDisabled();
  });

  it("marks handled only after the confirmation and shows the updated state", async () => {
    mocks.get.mockResolvedValue({ data: detail() });
    mocks.handled.mockResolvedValue({ data: detail({ handled_at: "2031-03-10T05:00:00Z" }) });
    render(<ReplyDetail replyId="r1" />);

    await userEvent.click(await screen.findByRole("button", { name: "Mark handled" }));
    expect(mocks.handled).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(dialog.querySelector("footer button:last-child") as HTMLElement);

    expect(await screen.findByText(/^Handled /)).toBeInTheDocument();
    expect(mocks.handled).toHaveBeenCalledWith({ path: { reply_id: "r1" } });
    expect(screen.getByRole("button", { name: "Mark handled" })).toBeDisabled();
  });

  it("labels an unclear reply after the confirmation", async () => {
    mocks.get.mockResolvedValue({ data: detail({ category: "unclear", needs_attention: true }) });
    mocks.label.mockResolvedValue({ data: detail({ category: "not_now" }) });
    render(<ReplyDetail replyId="r1" />);

    const apply = await screen.findByRole("button", { name: "Apply label" });
    expect(apply).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText("Label this reply as"), "not_now");
    await userEvent.click(apply);
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("may stop the sequence");
    await userEvent.click(dialog.querySelector("footer button:last-child") as HTMLElement);

    expect(await screen.findByText("Not now")).toBeInTheDocument();
    expect(mocks.label).toHaveBeenCalledWith({
      path: { reply_id: "r1" },
      body: { category: "not_now" },
    });
  });

  it("explains a refused relabel with the server's problem code", async () => {
    mocks.get.mockResolvedValue({ data: detail({ category: "unclear", needs_attention: true }) });
    mocks.label.mockResolvedValue({
      error: { detail: "x", code: "not_relabelable" },
      response: { status: 409 },
    });
    render(<ReplyDetail replyId="r1" />);

    await userEvent.selectOptions(await screen.findByLabelText("Label this reply as"), "interested");
    await userEvent.click(screen.getByRole("button", { name: "Apply label" }));
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(dialog.querySelector("footer button:last-child") as HTMLElement);

    expect(await screen.findByRole("alert")).toHaveTextContent("unclear or unclassified");
  });

  it("hides the actions and explains why when the viewer cannot act", async () => {
    mocks.get.mockResolvedValue({ data: detail({ can_act: false, needs_attention: true }) });
    render(<ReplyDetail replyId="r1" />);

    expect(await screen.findByText(/Only the campaign owner or lead owner/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark handled" })).toBeNull();
    expect(screen.queryByLabelText("Label this reply as")).toBeNull();
    expect(screen.getByRole("button", { name: "Open in Outlook" })).toBeDisabled();
  });

  it("shows the not-found message with a way back when the reply cannot be loaded", async () => {
    mocks.get.mockResolvedValue({ response: { status: 404 } });
    render(<ReplyDetail replyId="missing" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("not found");
    expect(screen.getByRole("link", { name: "Back to Inbox" })).toHaveAttribute("href", "/replies");
  });

  const SENT = {
    direction: "outbound",
    subject: "Hello",
    text_body: "Hi Jane, quick question.",
    occurred_at: "2031-03-09T04:00:00Z",
    is_selected: false,
  };

  /** A reply entry with the body given, received after SENT. */
  function inbound(text_body: string) {
    return {
      direction: "inbound",
      subject: "Re: Hello",
      text_body,
      occurred_at: "2031-03-10T04:00:00Z",
      is_selected: true,
    };
  }

  /** Renders the screen for the thread given and returns the message cards in page order. */
  async function renderThread(thread: ReturnType<typeof inbound>[]) {
    mocks.get.mockResolvedValue({ data: detail({ thread }) });
    render(<ReplyDetail replyId="r1" />);
    await screen.findByText("Their reply");
    return screen.getAllByRole("article");
  }

  it("shows our email above the reply whatever order the entries arrive in", async () => {
    // Scenario: the reply is listed first; the page still reads oldest first.
    const cards = await renderThread([inbound("Sure."), SENT]);
    expect(cards[0]).toHaveTextContent("Our email");
    expect(cards[1]).toHaveTextContent("Their reply");
  });

  it("shows an Outlook quote as the original email above the reply when no sent copy exists", async () => {
    // Scenario: real mail; the quoted email is its own card and the reply holds only the new words.
    const quote = "________________________________\nFrom: Rep\nSent: Monday\nTo: Jane\nSubject: Hello\n\nOur offer";
    const cards = await renderThread([inbound(`I'm not interested\n${quote}`)]);
    expect(cards[0]).toHaveTextContent("Original email");
    expect(cards[0]).toHaveTextContent("Our offer");
    expect(cards[1]).toHaveTextContent("I'm not interested");
    expect(cards[1]).not.toHaveTextContent("Our offer");
    expect(screen.queryByRole("button", { name: "Show quoted text" })).toBeNull();
  });

  it("keeps a Gmail quote behind a closed toggle when our email is in the thread", async () => {
    // Scenario: the quote is hidden at first and shown on request.
    await renderThread([SENT, inbound("I'm not interested\n\nOn 9 Mar 2031 Rep wrote:\n> Our offer")]);
    expect(screen.queryByText(/Our offer/)).toBeNull();
    const toggle = screen.getByRole("button", { name: "Show quoted text" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(screen.getByText(/Our offer/)).toBeInTheDocument();
    expect(screen.queryByText("Original email")).toBeNull();
  });

  it("shows a reply with no quote in full, with no toggle or extra card", async () => {
    // Scenario: nothing is detected, so the whole message is the reply.
    const cards = await renderThread([SENT, inbound("Sure, call me.")]);
    expect(cards).toHaveLength(2);
    expect(cards[1]).toHaveTextContent("Sure, call me.");
    expect(screen.queryByRole("button", { name: "Show quoted text" })).toBeNull();
  });
});
