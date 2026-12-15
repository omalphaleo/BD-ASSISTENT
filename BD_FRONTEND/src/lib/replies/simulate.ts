/**
 * Sample replies, limits and wording for the Simulate reply screen (task M6-B7).
 *
 * Needed so a demo or QA run can fill the reply box with a realistic text in one click, and so the
 * form's limits and failure sentences live in one tested place. Presentation only: which category
 * a simulated reply gets is decided afterwards by the server (the unsubscribe rule, then the
 * classifier), so a sample is a likely wording, never a promise (M6-B7 decision 3).
 */
import { stepLabel } from "@/lib/outbox/outbox";
import type { OutboxItem } from "@/lib/replies/api";
import { formatWhen } from "@/lib/replies/replies";

/** Longest reply text and subject the API accepts (mirrors `mail/reply_schemas.py`). */
export const MAX_REPLY_BODY_LENGTH = 10_000;
export const MAX_REPLY_SUBJECT_LENGTH = 255;

/** How many of the newest sent emails the picker offers. */
export const SENT_EMAIL_PICKER_SIZE = 50;

/** One selectable sample reply. */
export type SampleReply = Readonly<{ id: string; label: string; text: string }>;

/** Short sample replies, one per kind; wording avoids accidentally tripping the unsubscribe rule. */
export const SAMPLE_REPLIES: readonly SampleReply[] = [
  {
    id: "interested",
    label: "Interested",
    text: "Thanks for reaching out. This sounds interesting. Could we set up a short call next week?",
  },
  {
    id: "not_now",
    label: "Not now",
    text: "Thanks for the note. The timing is not right for us at the moment. Please check back in a few months.",
  },
  {
    id: "not_interested",
    label: "Not interested",
    text: "Thank you, but we are not interested in this.",
  },
  {
    id: "out_of_office",
    label: "Out of office",
    text: "I am out of the office until next Monday with limited access to email. I will reply when I am back.",
  },
  {
    id: "wrong_person",
    label: "Wrong person",
    text: "I am not the right person for this. You may want to contact our head of operations instead.",
  },
  {
    id: "unsubscribe",
    label: "Unsubscribe",
    text: "Please unsubscribe me from your emails.",
  },
  { id: "unclear", label: "Unclear", text: "Thanks, noted." },
];

/** The text of the sample with this id, or an empty string when there is none. */
export function sampleText(id: string): string {
  return SAMPLE_REPLIES.find((sample) => sample.id === id)?.text ?? "";
}

/** One line for the email picker: "Jane Doe · Q1 push · First email · 2031-03-10 09:30 IST". */
export function sentEmailLabel(item: OutboxItem): string {
  return [item.recipient_name, item.campaign_name, stepLabel(item.step), formatWhen(item.sent_at)].join(
    " · ",
  );
}

/** Plain-language text for a failed simulate call; `code` is the API's problem code when present. */
export function describeSimulateFailure(status: number | undefined, code?: string): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 403) return "You are not allowed to simulate replies.";
  if (status === 404) return "That email was not found.";
  if (status === 409 && code === "not_sent") return "That email has not been sent yet.";
  if (status === 409 && code === "simulation_not_allowed")
    return "Replies can only be simulated in test mode.";
  if (status === 409) return "The reply could not be stored.";
  if (status === 422)
    return `Check the reply text (1 to ${MAX_REPLY_BODY_LENGTH.toLocaleString("en-US")} characters) and subject.`;
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}
