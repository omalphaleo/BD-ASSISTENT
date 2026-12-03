/**
 * Layout shared by every /dev-testing page: the Dev testing tab row above the page (task T-261).
 *
 * Needed so Test recipients and Test clock show the same sub-navigation without repeating it in
 * every page file. Holds no logic; the server decides who may use each tool.
 */
import type { ReactNode } from "react";

import DevTestingTabs from "@/components/admin/DevTestingTabs";

/** Renders the Dev testing tabs, then the page. */
export default function DevTestingLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <>
      <DevTestingTabs />
      {children}
    </>
  );
}
