/**
 * Tests for the lead display helpers: assignment wording and contact history wording
 * (tasks M3-B3 and M3-B4).
 *
 * Needed so the names, counts and sentences shown on the Unassigned screen, the contact history
 * and the same-account note cannot change unnoticed. The helpers are pure functions.
 */
import { describe, expect, it } from "vitest";

import { assignedNotice, leadName } from "@/lib/lead/assignment";
import { describeContact, sameAccountMessage } from "@/lib/lead/history";

describe("leadName", () => {
  it("joins first and last name", () => {
    expect(leadName({ first_name: "Jane", last_name: "Doe" })).toBe("Jane Doe");
  });

  it("shows only the first name when there is no last name", () => {
    expect(leadName({ first_name: "Jane", last_name: null })).toBe("Jane");
  });
});

describe("assignedNotice", () => {
  it("counts the assigned leads", () => {
    expect(assignedNotice(1, 0)).toBe("Assigned 1 lead.");
    expect(assignedNotice(3, 0)).toBe("Assigned 3 leads.");
  });

  it("mentions leads that already had the owner", () => {
    expect(assignedNotice(2, 1)).toBe("Assigned 2 leads. 1 lead already had this owner.");
  });

  it("says nothing changed when every lead already had the owner", () => {
    expect(assignedNotice(0, 2)).toBe("No change: 2 leads already had this owner.");
  });
});

describe("describeContact", () => {
  it("names the rep for an outbound contact", () => {
    expect(describeContact({ direction: "outbound", status: "sent", rep_email: "a@x.example" })).toBe(
      "Email sent by a@x.example",
    );
  });

  it("describes an inbound reply", () => {
    expect(describeContact({ direction: "inbound", status: "replied", rep_email: null })).toBe(
      "Email replied from the lead",
    );
  });

  it("falls back when the rep no longer exists or the status is new", () => {
    expect(describeContact({ direction: "outbound", status: "demoed", rep_email: null })).toBe(
      "Email demo booked by a former user",
    );
    expect(describeContact({ direction: "outbound", status: "snoozed", rep_email: "a@x.example" })).toBe(
      "Email snoozed by a@x.example",
    );
  });
});

describe("sameAccountMessage", () => {
  it("is null when no colleague is engaging the company", () => {
    expect(sameAccountMessage([])).toBeNull();
  });

  it("names one, two or many colleagues", () => {
    expect(sameAccountMessage(["a@x.example"])).toBe("a@x.example is already engaging this company.");
    expect(sameAccountMessage(["a@x.example", "b@x.example"])).toBe(
      "a@x.example and b@x.example are already engaging this company.",
    );
    expect(sameAccountMessage(["a@x.example", "b@x.example", "c@x.example", "d@x.example"])).toBe(
      "a@x.example, b@x.example and 2 more are already engaging this company.",
    );
  });
});
