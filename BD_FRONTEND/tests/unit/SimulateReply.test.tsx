/**
 * Component and helper tests for the Simulate reply screen (task M6-B7).
 *
 * Needed so the form appears only in test mode, fills from a sample, sends exactly the picked
 * email, text and optional subject, and words each server refusal plainly. The generated API
 * client is faked, so no request is sent; every value below is synthetic.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SimulateReplyForm from "@/components/simulate-reply/SimulateReplyForm";
import { describeSimulateFailure, sampleText, SAMPLE_REPLIES } from "@/lib/replies/simulate";

const mocks = vi.hoisted(() => ({
  simulate: vi.fn(),
  outbox: vi.fn(),
  campaigns: vi.fn(),
  mode: vi.fn(),
}));

vi.mock("@/lib/replies/api", () => ({
  simulateReplyRepliesSimulatePost: mocks.simulate,
  listOutboxOutboxGet: mocks.outbox,
}));
// use-sending-mode and the campaign picker read through the Outbox client door.
vi.mock("@/lib/outbox/api", () => ({
  getSendingModeComplianceSendingModeGet: mocks.mode,
  listCampaignsCampaignsGet: mocks.campaigns,
  getOutboxMessageOutboxMessageIdGet: vi.fn(),
  listOutboxOutboxGet: vi.fn(),
}));

const email = {
  message_id: "m1",
  recipient_name: "Jane Doe",
  recipient_address: "jane@example.com",
  campaign_id: "c1",
  campaign_name: "Q1 push",
  step: "first_email",
  status: "sent",
  sent_at: "2031-03-10T04:00:00Z",
  has_copy: true,
};

beforeEach(() => {
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.mode.mockResolvedValue({ data: { real_sending_enabled: false } });
  mocks.campaigns.mockResolvedValue({ data: { items: [{ id: "c1", name: "Q1 push" }] } });
  mocks.outbox.mockResolvedValue({ data: { items: [email], total: 1, limit: 50, offset: 0 } });
});

describe("SimulateReplyForm", () => {
  it("shows only a note, and no form, when real sending is on", async () => {
    mocks.mode.mockResolvedValue({ data: { real_sending_enabled: true } });
    render(<SimulateReplyForm />);

    expect(await screen.findByText(/available only in test mode/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Email to reply to")).toBeNull();
  });

  it("asks for the newest sent emails and keeps Simulate disabled until email and text are set", async () => {
    render(<SimulateReplyForm />);

    await screen.findByRole("option", { name: /Jane Doe · Q1 push · First email/ });
    expect(mocks.outbox).toHaveBeenCalledWith({
      query: { status: "sent", campaign_id: undefined, limit: 50, offset: 0 },
    });
    expect(screen.getByRole("button", { name: "Simulate reply" })).toBeDisabled();
  });

  it("fills the reply text from a sample and sends the picked email, text and no subject", async () => {
    mocks.simulate.mockResolvedValue({ data: { reply_id: "r1", triage_queued: true } });
    render(<SimulateReplyForm />);
    await screen.findByRole("option", { name: /Jane Doe/ });

    await userEvent.selectOptions(screen.getByLabelText("Email to reply to"), "m1");
    await userEvent.selectOptions(screen.getByLabelText("Sample reply"), "unsubscribe");
    expect(screen.getByLabelText(/Reply text/)).toHaveValue(sampleText("unsubscribe"));
    await userEvent.click(screen.getByRole("button", { name: "Simulate reply" }));

    expect(mocks.simulate).toHaveBeenCalledWith({
      body: { message_id: "m1", body: sampleText("unsubscribe"), subject: undefined },
    });
    expect(await screen.findByRole("status")).toHaveTextContent("appears in Replies shortly");
    expect(screen.getByRole("link", { name: "Open Replies" })).toHaveAttribute("href", "/replies");
  });

  it("sends a typed subject and says so when a triage job was already waiting", async () => {
    mocks.simulate.mockResolvedValue({ data: { reply_id: "r1", triage_queued: false } });
    render(<SimulateReplyForm />);
    await screen.findByRole("option", { name: /Jane Doe/ });

    await userEvent.selectOptions(screen.getByLabelText("Email to reply to"), "m1");
    await userEvent.type(screen.getByLabelText(/Reply text/), "Hello");
    await userEvent.type(screen.getByLabelText("Subject"), "Re: custom");
    await userEvent.click(screen.getByRole("button", { name: "Simulate reply" }));

    expect(mocks.simulate).toHaveBeenCalledWith({
      body: { message_id: "m1", body: "Hello", subject: "Re: custom" },
    });
    expect(await screen.findByRole("status")).toHaveTextContent("already waiting");
  });

  it("shows the fixed refusal text when the server answers 409 not_sent", async () => {
    mocks.simulate.mockResolvedValue({
      error: { detail: "x", code: "not_sent" },
      response: { status: 409 },
    });
    render(<SimulateReplyForm />);
    await screen.findByRole("option", { name: /Jane Doe/ });

    await userEvent.selectOptions(screen.getByLabelText("Email to reply to"), "m1");
    await userEvent.type(screen.getByLabelText(/Reply text/), "Hello");
    await userEvent.click(screen.getByRole("button", { name: "Simulate reply" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("has not been sent yet");
  });
});

describe("simulate helpers", () => {
  it("has a non-empty sample for every kind and an empty text for an unknown id", () => {
    expect(SAMPLE_REPLIES.length).toBeGreaterThanOrEqual(7);
    expect(SAMPLE_REPLIES.every((sample) => sample.text.length > 0)).toBe(true);
    expect(sampleText("nope")).toBe("");
  });

  it("words each API failure plainly", () => {
    expect(describeSimulateFailure(undefined)).toContain("Cannot reach");
    expect(describeSimulateFailure(403)).toContain("not allowed");
    expect(describeSimulateFailure(404)).toBe("That email was not found.");
    expect(describeSimulateFailure(409, "not_sent")).toContain("not been sent");
    expect(describeSimulateFailure(409, "simulation_not_allowed")).toContain("test mode");
    expect(describeSimulateFailure(409, "simulation_failed")).toContain("could not be stored");
    expect(describeSimulateFailure(422)).toContain("10,000");
    expect(describeSimulateFailure(500)).toContain("Something went wrong");
  });
});
