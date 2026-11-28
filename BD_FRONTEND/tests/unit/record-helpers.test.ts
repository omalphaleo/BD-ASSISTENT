/**
 * Tests for the lead page display helpers (tasks M3-B5 and M3-B6).
 *
 * Needed so the names, places, timeline sentences and the erase summary cannot change
 * unnoticed. The helpers are pure functions: no network and no server rule is involved.
 */
import { describe, expect, it } from "vitest";

import { describeErasure, describeEvent, fullName, placeOf, totalRemoved } from "@/lib/lead/record";

describe("fullName and placeOf", () => {
  it("joins the names that are present", () => {
    expect(fullName({ first_name: "Jane", last_name: "Doe" })).toBe("Jane Doe");
    expect(fullName({ first_name: "Jane", last_name: null })).toBe("Jane");
  });

  it("joins the place parts that are present, or is null", () => {
    expect(placeOf({ city: "Pune", state: null, country: "India" })).toBe("Pune, India");
    expect(placeOf({ city: null, state: null, country: null })).toBeNull();
  });
});

describe("describeEvent", () => {
  it("names flag events with the flag's label", () => {
    expect(describeEvent("flag.set", { flag_type: "handed_off_to_sales" })).toBe(
      "Flag set: Handed off to sales",
    );
    expect(describeEvent("flag.cleared", { flag_type: "partner" })).toBe("Flag cleared: Partner");
  });

  it("names the other known events", () => {
    expect(describeEvent("note.added", { note_id: "n" })).toBe("Note added");
    expect(describeEvent("owner.assigned", null)).toBe("Owner assigned");
    expect(describeEvent("person.merged", {})).toBe("Merged with a duplicate record");
  });

  it("falls back to the event's own words for a code this build does not know", () => {
    expect(describeEvent("import.updated", null)).toBe("Import updated");
    expect(describeEvent("flag.set", "not an object")).toBe("Flag set: unknown");
  });
});

describe("describeErasure", () => {
  const counts = { people: 1, person_emails: 2, lead_notes: 3 };

  it("sums the removed rows", () => {
    expect(totalRemoved(counts)).toBe(6);
  });

  it("says how many related records went and how many opt-outs were added", () => {
    expect(describeErasure(counts, 2)).toBe(
      "Erased the lead and 5 related records. 2 addresses were added to the opt-out list.",
    );
    expect(describeErasure({ people: 1, person_emails: 1 }, 1)).toBe(
      "Erased the lead and 1 related record. 1 address was added to the opt-out list.",
    );
  });

  it("says so when every address was already opted out", () => {
    expect(describeErasure({ people: 1 }, 0)).toBe(
      "Erased the lead and 0 related records. The addresses were already on the opt-out list.",
    );
  });
});
