/**
 * Component and helper tests for the eligibility panel (task M3-B7).
 *
 * Needed so the "may be contacted" state, the list of blocking reasons in plain words, the
 * non-blocking warning, the fallback for a code this build does not know, and the display of the
 * server's refusals cannot regress unnoticed. The generated API client is faked, so no request is
 * sent. The wording helpers are pure functions, tested here too.
 */
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import EligibilityPanel from "@/components/lead/EligibilityPanel";
import { reasonText, warningText } from "@/lib/lead/eligibility";

const mocks = vi.hoisted(() => ({ eligibility: vi.fn() }));

vi.mock("@/lib/api-client", () => ({
  getEligibilityPeoplePersonIdEligibilityGet: mocks.eligibility,
}));

function ok(data: unknown) {
  return { data, response: { status: 200 } };
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("EligibilityPanel", () => {
  it("says the lead may be contacted when no reason blocks", async () => {
    mocks.eligibility.mockResolvedValue(ok({ eligible: true, reasons: [], warnings: [] }));
    render(<EligibilityPanel personId="p1" />);

    expect(await screen.findByText("May be contacted.")).toBeInTheDocument();
    expect(mocks.eligibility).toHaveBeenCalledWith({ path: { person_id: "p1" } });
  });

  it("lists every blocking reason in plain words", async () => {
    mocks.eligibility.mockResolvedValue(
      ok({ eligible: false, reasons: ["opted_out", "replied"], warnings: [] }),
    );
    render(<EligibilityPanel personId="p1" />);

    expect(await screen.findByText("Not eligible to be contacted:")).toBeInTheDocument();
    expect(screen.getByText(reasonText("opted_out"))).toBeInTheDocument();
    expect(screen.getByText(reasonText("replied"))).toBeInTheDocument();
    expect(screen.queryByText("May be contacted.")).toBeNull();
  });

  it("shows a warning next to an eligible lead without blocking it", async () => {
    mocks.eligibility.mockResolvedValue(
      ok({ eligible: true, reasons: [], warnings: ["unverified_email"] }),
    );
    render(<EligibilityPanel personId="p1" />);

    expect(await screen.findByText("May be contacted.")).toBeInTheDocument();
    expect(screen.getByText(warningText("unverified_email"))).toBeInTheDocument();
  });

  it("an unknown lead shows the server's message", async () => {
    mocks.eligibility.mockResolvedValue({ error: {}, response: { status: 404 } });
    render(<EligibilityPanel personId="p1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("no longer exists");
  });
});

describe("eligibility wording", () => {
  it("words every known reason and warning code", () => {
    for (const code of [
      "opted_out",
      "no_usable_email",
      "replied",
      "qualified_or_handed_off",
      "possible_duplicate",
      "cooling_off",
      "contact_limit",
    ]) {
      expect(reasonText(code)).not.toBe(code);
      expect(reasonText(code).endsWith(".")).toBe(true);
    }
    expect(warningText("unverified_email")).toContain("verified");
  });

  it("falls back to a readable form of a code this build does not know", () => {
    expect(reasonText("new_rule")).toBe("New rule");
    expect(warningText("odd_warning")).toBe("Odd warning");
  });
});
