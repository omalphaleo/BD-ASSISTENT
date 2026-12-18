"use client";

/**
 * Screen host for one import opened from its URL (task M2-A4 UI).
 *
 * Needed so a refresh, a bookmark or a shared link returns to the right place: it loads the
 * import once, picks the step from its status (not started goes back into the wizard, anything
 * else shows progress, see lib/import/progress.ts) and then moves between steps in component
 * state. Before the import starts, "Leave without importing" goes back to the upload page
 * without calling the server (the import stays resumable). It holds no business rules.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import "@/lib/api-client";
import { useCurrentUser } from "@/lib/auth-context";
import { getImportStatusImportsImportIdGet } from "@/lib/api/sdk.gen";
import type { ImportFileResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import {
  canAssignOwners,
  stageForImport,
  type ImportStage,
} from "@/lib/import/progress";

import ImportProgress from "@/components/import/ImportProgress";
import MappingStep from "@/components/import/MappingStep";
import PreviewStep from "@/components/import/PreviewStep";

type Props = Readonly<{ importId: string }>;

const UPLOAD_PAGE = "/leads/import";

/** Loads the import, then renders the step for its stage. */
export default function ImportRunner({ importId }: Props) {
  const user = useCurrentUser();
  const [stage, setStage] = useState<ImportStage | null>(null);
  const [imported, setImported] = useState<ImportFileResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await getImportStatusImportsImportIdGet({ path: { import_id: importId } });
      if (cancelled) return;
      if (result.data) {
        setImported(result.data);
        setStage(stageForImport(result.data));
      }
      else setError(errorMessage(result.error, result.response));
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [importId]);

  if (stage === null) {
    return (
      <section>
        {error ? (
          <>
            <p role="alert">{error}</p>
            <Link href={UPLOAD_PAGE}>Back to import</Link>
          </>
        ) : (
          <p>Loading the import…</p>
        )}
      </section>
    );
  }

  // Progress, then the full report once finished (T-271). `fit-page` makes the report's lists
  // fill the window like the report route does; the page adds no wrapper of its own so the
  // class sits directly under the app area.
  if (stage === "progress") {
    return (
      <section className="fit-page">
        <ImportProgress
          importId={importId}
          canAssign={canAssignOwners(user.role)}
          filename={imported?.filename}
          uploadedAt={imported?.created_at}
          worksheet={imported?.worksheet}
          defaultCountry={imported?.default_country}
        />
      </section>
    );
  }

  const leaveLink = (
    <Link className="leave-link" href={UPLOAD_PAGE}>
      Leave without importing
    </Link>
  );

  return (
    <section>
      {stage === "worksheet" && (
        <p role="alert">
          This workbook has several worksheets and none was chosen. Upload the file again to pick
          one.
        </p>
      )}
      {/* The separate profile step is gone: the profile bar lives inside the mapping step. */}
      {(stage === "profile" || stage === "mapping") && (
        <MappingStep
          importId={importId}
          onDone={() => setStage("preview")}
          leave={leaveLink}
          initialProfileId={imported?.source_profile_id ?? null}
          initialCountry={imported?.default_country ?? null}
        />
      )}
      {stage === "preview" && (
        <PreviewStep
          importId={importId}
          onBack={() => setStage("mapping")}
          onStarted={() => setStage("progress")}
          leave={leaveLink}
        />
      )}
      {/* Mapping and preview place the link inside their own action row. */}
      {stage === "worksheet" && <p>{leaveLink}</p>}
    </section>
  );
}
