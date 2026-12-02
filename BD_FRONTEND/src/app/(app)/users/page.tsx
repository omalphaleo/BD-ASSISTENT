/**
 * Empty shell for the Users screen (task B3; shown inside the Admin tabs since T-213).
 *
 * Needed so the route exists now; the admin user list and edit screens need the user management
 * API (backend task A7) and are built after it. The Admin tab row is shown here because Users is
 * an Admin tab although its route is /users.
 */
import AdminTabs from "@/components/admin/AdminTabs";
import PlaceholderPage from "@/components/PlaceholderPage";

/** Renders the Admin tabs and the placeholder for Users. */
export default function UsersPage() {
  return (
    <>
      <AdminTabs />
      <PlaceholderPage
        title="Users"
        availability="The user list and edit screens follow the user management API (A7)."
      />
    </>
  );
}
