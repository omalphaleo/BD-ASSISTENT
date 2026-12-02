/**
 * Layout shared by every /admin page: the Admin tab row above the page (task T-213).
 *
 * Needed so each admin screen shows the same sub-navigation without repeating it in every page
 * file. Holds no logic; the server decides who may open each screen.
 */
import type { ReactNode } from "react";

import AdminTabs from "@/components/admin/AdminTabs";

/** Renders the Admin tabs, then the page. */
export default function AdminLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <>
      <AdminTabs />
      {children}
    </>
  );
}
