/**
 * One import, opened by its id: wizard step, progress or result (task M2-A4 UI).
 *
 * Needed so the import has an address: refreshing the page or opening a shared link returns to the
 * right step (the host picks it from the import's status). The page only reads the id from the
 * URL and renders the client component, which holds no business rules.
 */
import ImportRunner from "@/components/import/ImportRunner";

/** Renders the host for the import named in the URL (no page heading, T-271). */
export default async function ImportPage({
  params,
}: Readonly<{ params: Promise<{ importId: string }> }>) {
  const { importId } = await params;
  // No wrapper section: ImportRunner renders its own so the progress/report stage can fit the window.
  return <ImportRunner importId={importId} />;
}
