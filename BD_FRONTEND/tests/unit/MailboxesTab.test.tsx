/**
 * Component tests for the shared Mailboxes tab (tasks T-547, T-548).
 *
 * Needed so a rep keeps seeing only the "My mailboxes" view (no approval queue, no directory)
 * while an admin gets the "Mailboxes" view with both admin sections. The child screens are
 * faked, so no request is sent; the users are synthetic.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import MailboxesTab from "@/components/admin/mailboxes/MailboxesTab";
import { AuthProvider } from "@/lib/auth-context";

// Stand-ins for the screens: each has its own tests and talks to the API.
vi.mock("@/components/mailboxes/MailboxesScreen", () => ({
  default: ({ variant, children }: { variant: string; children?: React.ReactNode }) => (
    <div>
      <p>own mailboxes screen ({variant})</p>
      {children}
    </div>
  ),
}));
vi.mock("@/components/admin/mailboxes/ApprovalsCard", () => ({ default: () => <p>approval queue</p> }));
vi.mock("@/components/admin/mailboxes/AllMailboxesCard", () => ({ default: () => <p>all mailboxes directory</p> }));
vi.mock("@/lib/admin/api", () => ({ listUsersUsersGet: () => Promise.resolve({ data: [] }) }));

/** Renders the tab for a role inside the provider the real (app) layout supplies. */
function renderTab(role: "rep" | "admin") {
  const user = { id: "1", email: `${role}@example.test`, role, must_change_password: false } as const;
  return render(
    <AuthProvider user={user} csrfToken="test-csrf-token">
      <MailboxesTab />
    </AuthProvider>,
  );
}

describe("MailboxesTab", () => {
  it("rep: the rep view only, no queue and no directory", () => {
    renderTab("rep");

    expect(screen.getByText("own mailboxes screen (rep)")).toBeInTheDocument();
    expect(screen.queryByText("approval queue")).not.toBeInTheDocument();
    expect(screen.queryByText("all mailboxes directory")).not.toBeInTheDocument();
  });

  it("admin: the admin view with the approval queue and the directory", async () => {
    renderTab("admin");

    expect(screen.getByText("own mailboxes screen (admin)")).toBeInTheDocument();
    expect(await screen.findByText("approval queue")).toBeInTheDocument();
    expect(screen.getByText("all mailboxes directory")).toBeInTheDocument();
  });
});
