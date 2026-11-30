"use client";

/**
 * Entry of the import wizard: the upload step and the upload history (M2-A1, M2-A2, M2-A4 UI, T-175).
 *
 * Needed so a finished upload moves to the import's own address, /leads/import/[importId], where
 * ImportRunner shows the profile, mapping, preview and progress steps. Giving the import a URL is
 * what lets a refresh or a shared link resume it. The history table below the upload form is
 * reloaded when an upload succeeds. It holds no business rules.
 */
import { useRouter } from "next/navigation";
import { useState } from "react";

import ImportHistory from "@/components/import/ImportHistory";
import UploadWizard from "@/components/import/UploadWizard";

/** Renders the upload step and history; opens the import's page once the file is ready. */
export default function ImportWizard() {
  const router = useRouter();
  const [historyVersion, setHistoryVersion] = useState(0);

  return (
    <>
      <UploadWizard
        onReady={(upload) => {
          setHistoryVersion((version) => version + 1);
          router.push(`/leads/import/${upload.id}`);
        }}
      />
      <ImportHistory refreshKey={historyVersion} />
    </>
  );
}
