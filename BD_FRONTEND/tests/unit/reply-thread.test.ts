/**
 * Unit tests for the conversation display helpers (order and quoted-text splitting).
 *
 * Needed because a wrong split would hide what a lead wrote behind a toggle. Pure functions, no
 * rendering; all text is synthetic.
 */
import { describe, expect, it } from "vitest";

import { sortThread, splitQuotedText } from "@/lib/replies/thread";

const NEW_TEXT = "I'm not interested";

describe("splitQuotedText", () => {
  it.each([
    ["an underscore line", "________________________________\nFrom: Rep\nOur email"],
    ["a header block", "From: Rep\nSent: Monday\nTo: Jane\nSubject: Hello\n\nOur email"],
    ["bold header fields", "*From:* Rep\n*Sent:* Monday\n*Subject:* Hello\nOur email"],
    ["an Original Message line", "-----Original Message-----\nOur email"],
    ["a Gmail header", "On Mon, 9 Mar 2031 at 09:30, Rep <rep@example.com> wrote:\n> Our email"],
    ["a wrapped Gmail header", "On Mon, 9 Mar 2031 at 09:30, Rep\n<rep@example.com> wrote:\n> Our email"],
    ["a Gmail header without marks", "On 9 Mar 2031 Rep wrote:\nOur email"],
    ["marked lines only", "> Our email\n> second line"],
  ])("separates the new text from a quote starting with %s", (_name, quote) => {
    // Scenario: each mail client's quote style leaves only the new words and keeps the rest.
    expect(splitQuotedText(`${NEW_TEXT}\r\n\r\n${quote}`)).toEqual({ text: NEW_TEXT, quoted: quote });
  });

  it("keeps an answer written under the quoted lines", () => {
    // Scenario: bottom posting; the words after the ">" block are new, so they stay visible.
    const split = splitQuotedText("Hi,\nOn 9 Mar 2031 Rep wrote:\n> Can we talk?\n\nNo thanks.");
    expect(split.text).toContain("No thanks.");
    expect(split.quoted).toContain("> Can we talk?");
  });

  it.each([
    ["no quote", "No thanks.\nFrom: now on, please do not write."],
    ["prose ending in wrote", "On Monday my manager wrote:\nplease stop."],
    ["a quote with nothing new above it", "> Our email"],
  ])("returns the whole message for %s", (_name, body) => {
    // Scenario: nothing to separate, or nothing would be left, so nothing is hidden.
    expect(splitQuotedText(body)).toEqual({ text: body, quoted: null });
  });
});

describe("sortThread", () => {
  it("orders oldest first and puts our email before a reply of the same instant", () => {
    // Scenario: entries given newest first come back in the order they happened.
    const later = { direction: "inbound", occurred_at: "2031-03-11T04:00:00Z" };
    const reply = { direction: "inbound", occurred_at: "2031-03-10T04:00:00Z" };
    const sent = { direction: "outbound", occurred_at: "2031-03-10T04:00:00Z" };
    expect(sortThread([later, reply, sent])).toEqual([sent, reply, later]);
  });
});
