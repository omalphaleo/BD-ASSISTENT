/**
 * The Dashboard route (task M5-A10; the shell came from M5-A0).
 *
 * Needed so the activity page is reachable at /dashboard from the menu. The page only renders the
 * client component; the figures, the scope per role and every permission are enforced by the
 * server (D-102).
 */
import Dashboard from "@/components/dashboard/Dashboard";

/** Renders the dashboard. */
export default function DashboardPage() {
  return <Dashboard />;
}
