/**
 * Component test for the Mappings admin page body (D-114).
 *
 * Needed so the page keeps showing only the manual (industry and state) mappings now that the
 * Source profile tab moved into the import mapping step. The screen itself is faked.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import MappingsHub from "@/components/admin/MappingsHub";

vi.mock("@/components/admin/MappingsScreen", () => ({ default: () => <p>manual-screen</p> }));

describe("MappingsHub", () => {
  it("shows the manual mappings and no Source profile tab", () => {
    render(<MappingsHub />);

    expect(screen.getByText("manual-screen")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Source profile" })).toBeNull();
  });
});
