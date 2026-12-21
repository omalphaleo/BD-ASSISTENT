/**
 * Component tests for the Settings page breadcrumb heading (task T-609).
 *
 * Needed so the shared path above the Settings tab bars keeps one contract: parents link when
 * given an href, the last segment is the page's only h1 and is not a link.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import PageBreadcrumb from "@/components/ui/PageBreadcrumb";

describe("PageBreadcrumb", () => {
  it("renders parents as links where given, and the last segment as the non-link h1", () => {
    render(
      <PageBreadcrumb
        items={[
          { label: "Settings" },
          { label: "Configuration", href: "/admin/limits" },
          { label: "Mailboxes" },
        ]}
      />,
    );
    expect(screen.getByRole("link", { name: "Configuration" })).toHaveAttribute("href", "/admin/limits");
    // "Settings" has no landing page, so it is plain text, not a link.
    expect(screen.queryByRole("link", { name: "Settings" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Mailboxes");
    expect(screen.queryByRole("link", { name: "Mailboxes" })).not.toBeInTheDocument();
  });
});
