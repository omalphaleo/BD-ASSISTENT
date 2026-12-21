/**
 * The Users screen (A7; shown inside the Admin tabs since T-213).
 *
 * Needed so an admin can manage accounts at /users (the route is kept, decision D9). The Admin tab
 * row is shown here because Users is an Admin tab although its route is /users. The list and the
 * actions are in the client component; the server enforces who may use them.
 */
import AdminTabs from "@/components/admin/AdminTabs";
import UsersPanel from "@/components/admin/users/UsersPanel";
import PageHeader from "@/components/ui/PageHeader";

/** Renders the Admin tabs and the users screen. */
export default function UsersPage() {
  return (
    <>
      {/* Tab bar first, then the header: same order as the /admin pages. */}
      <AdminTabs />
      <PageHeader
        description="Invite people, see who has set a password, and manage roles and access."
      />
      <UsersPanel />
    </>
  );
}
