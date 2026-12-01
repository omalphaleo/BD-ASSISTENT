/**
 * Import screen: hosts the upload step (tasks M2-A1 and M2-A4 UI).
 *
 * Needed so the Import menu entry leads to the upload; once a file is ready the browser moves to
 * /leads/import/[importId], which shows profile, mapping, preview and progress. The page only
 * hosts the client component, which holds no business rules.
 */
import ImportTabs from "@/components/import/ImportTabs";
import ImportWizard from "@/components/import/ImportWizard";

/** Renders the Import sub-tabs and the import wizard (no page heading, T-194). */
export default function ImportPage() {
  return (
    <section>
      <ImportTabs active="upload" />
      <ImportWizard />
    </section>
  );
}
