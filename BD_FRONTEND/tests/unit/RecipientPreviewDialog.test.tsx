/**
 * Component tests for "Preview as recipient" on the review page (T-528).
 *
 * Needed so the button and its dialog cannot regress: the button sits on each opened email card
 * (also for a read-only manager), a click fetches the preview for that sequence and step, the
 * subject and the email frame appear with the "saved draft" note, the server's 409 message and a
 * retry work, and every reopen fetches again instead of reusing a stale preview. The generated
 * API client and the signed-in user are faked, so no request is sent; all content is synthetic.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SequenceReview from "@/components/review/SequenceReview";
import { describePreviewFailure } from "@/lib/review/review";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  preview: vi.fn(),
  role: { current: "rep" },
}));

vi.mock("@/lib/review/api", () => ({
  getSequenceSequencesSequenceIdGet: mocks.get,
  previewEmailSequencesSequenceIdEmailsStepPreviewGet: mocks.preview,
}));
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ id: "rep1", role: mocks.role.current }),
}));

function email(step: number) {
  return {
    step,
    subject: step === 1 ? "A subject" : null,
    body: `Hi Ada,\n\nOpening ${step}\n\nBest, Rep`,
    ai_sections: step === 1 ? { subject: "A subject", opening: "Opening 1" } : { opening: "x" },
    validation_status: "passed",
    checks: [{ check: "length_limits", status: "passed", message: "" }],
    has_history: false,
  };
}

const detail = {
  summary: {
    id: "s1",
    campaign_id: "c1",
    campaign_name: "Q1 push",
    status: "ready",
    lead_name: "Ada Doe",
    lead_id: "person-1",
    lead_title: "CTO",
    lead_email: "ada@example.com",
    company_name: "Acme",
    warning_count: 0,
    failure_count: 0,
    approval_state: "not_requested",
    approval_feedback: null,
    owner_id: "rep1",
    updated_at: "2026-11-30T10:00:00Z",
  },
  emails: [email(1), email(2), email(3)],
  guidance: { voice_tone: "warm", size_profile: "mid-market", industry_profile: "IT" },
};

const previewData = {
  subject: "A subject",
  html_body: '<p>Hello Ada</p><img src="https://alphaleo.tech/logo.png" alt="Alphaleo">',
  text_body: "Hello Ada",
};
const ok = (data: unknown) => ({ data, response: { status: 200 } });
const failure = (status: number, error: unknown = {}) => ({ error, response: { status } });

/** Expands one email card and returns it. */
async function openCard(user: ReturnType<typeof userEvent.setup>, name: string) {
  const card = await screen.findByRole("article", { name });
  await user.click(within(card).getByRole("button", { expanded: false }));
  return card;
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.role.current = "rep";
  mocks.get.mockResolvedValue(ok(detail));
  mocks.preview.mockResolvedValue(ok(previewData));
});

describe("Preview as recipient", () => {
  it("shows the button on an opened email card", async () => {
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);

    const card = await openCard(user, "First email");

    expect(within(card).getByRole("button", { name: "Preview as recipient" })).toBeInTheDocument();
  });

  it("opens the dialog, asks for that sequence and step, and shows subject and email", async () => {
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    const card = await openCard(user, "Follow-up 1");

    await user.click(within(card).getByRole("button", { name: "Preview as recipient" }));

    const dialog = await screen.findByRole("dialog", { name: "Preview as recipient" });
    expect(mocks.preview).toHaveBeenCalledWith({ path: { sequence_id: "s1", step: 2 } });
    expect(await within(dialog).findByText("A subject")).toBeInTheDocument();
    const frame = within(dialog).getByTitle("Email as the recipient sees it");
    expect(frame).toHaveAttribute("srcdoc", expect.stringContaining("Hello Ada"));
    expect(frame).toHaveAttribute("srcdoc", expect.stringContaining("https://alphaleo.tech/logo.png"));
    expect(within(dialog).getByText("Shows the saved draft. Save your edits first.")).toBeInTheDocument();
  });

  it("shows the server's 409 message", async () => {
    const user = userEvent.setup();
    mocks.preview.mockResolvedValue(failure(409, { detail: "This email has no text yet" }));
    render(<SequenceReview sequenceId="s1" />);
    const card = await openCard(user, "First email");

    await user.click(within(card).getByRole("button", { name: "Preview as recipient" }));

    expect(await screen.findByText("This email has no text yet")).toBeInTheDocument();
    expect(screen.queryByTitle("Email as the recipient sees it")).not.toBeInTheDocument();
  });

  it("offers Try again after an error and fetches again", async () => {
    const user = userEvent.setup();
    mocks.preview.mockResolvedValueOnce(failure(500));
    render(<SequenceReview sequenceId="s1" />);
    const card = await openCard(user, "First email");
    await user.click(within(card).getByRole("button", { name: "Preview as recipient" }));
    expect(
      await screen.findByText("Could not load the preview. Please try again."),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByTitle("Email as the recipient sees it")).toBeInTheDocument();
    expect(mocks.preview).toHaveBeenCalledTimes(2);
  });

  it("closes, and fetches again on every reopen", async () => {
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);
    const card = await openCard(user, "First email");
    await user.click(within(card).getByRole("button", { name: "Preview as recipient" }));
    await screen.findByTitle("Email as the recipient sees it");

    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Preview as recipient" })).not.toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "Preview as recipient" }));

    await waitFor(() => expect(mocks.preview).toHaveBeenCalledTimes(2));
  });

  it("is also shown to a read-only manager", async () => {
    mocks.role.current = "manager";
    const user = userEvent.setup();
    render(<SequenceReview sequenceId="s1" />);

    const card = await openCard(user, "First email");

    expect(within(card).getByRole("button", { name: "Preview as recipient" })).toBeInTheDocument();
  });
});

describe("describePreviewFailure", () => {
  it("reads the 409 detail and gives plain text for the other failures", () => {
    expect(describePreviewFailure(409, { detail: "This email has no text yet" })).toBe(
      "This email has no text yet",
    );
    expect(describePreviewFailure(404)).toBe("This email no longer exists. Reload the page.");
    expect(describePreviewFailure(undefined)).toBe("Cannot reach the server. Please try again later.");
    expect(describePreviewFailure(500)).toBe("Could not load the preview. Please try again.");
  });
});
