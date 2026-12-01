/**
 * Component test for the Mappings page tabs (T-192).
 *
 * Needed so the page keeps its two areas, Source profile and Manual mapping, and switches
 * between them. Both child screens are replaced by stubs, so no API call is made.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import MappingsHub from "@/components/admin/MappingsHub";

// Stand-ins for the two real screens, which have their own tests.
vi.mock("@/components/import/SourceProfilesAdmin", () => ({
  default: () => <p>profiles-screen</p>,
}));
vi.mock("@/components/admin/MappingsScreen", () => ({
  default: () => <p>manual-screen</p>,
}));

describe("MappingsHub", () => {
  it("opens on Source profile and switches to Manual mapping and back", async () => {
    const user = userEvent.setup();
    render(<MappingsHub />);

    expect(screen.getByRole("button", { name: "Source profile" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByText("profiles-screen")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Manual mapping" }));
    expect(screen.getByText("manual-screen")).toBeInTheDocument();
    expect(screen.queryByText("profiles-screen")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Source profile" }));
    expect(screen.getByText("profiles-screen")).toBeInTheDocument();
  });
});
