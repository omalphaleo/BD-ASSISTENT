"use client";

/**
 * Report of a finished import: totals, why rows failed, what changed, downloads (task M2-A5 UI).
 *
 * Needed so the user can trust an import's result (D-050): the seven totals, the reason-coded
 * failures, a list of the leads that were updated and, on each total's box, a CSV download of
 * only that subset of rows (quarantined and rejected are separate files, D-111). Everything shown is what the server returns; the
 * server also decides who may download and writes the audit event, so a refusal is shown as the
 * server's message. File content comes from uploads, so it is rendered as plain text only.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import "@/lib/api-client";
import {
  downloadRowsImportsImportIdDownloadRowsCsvGet,
  getImportReportImportsImportIdReportGet,
} from "@/lib/api/sdk.gen";
import type { ImportReportResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import { reasonText, saveCsvResult, type CsvKind, type RowsType } from "@/lib/import/report";
import StatGrid, { type Stat } from "@/components/import/StatGrid";
import { statusText } from "@/lib/import/progress";

import ImportChangesList from "@/components/import/ImportChangesList";

type Props = Readonly<{ importId: string }>;

const MESSAGE_FAILED_IMPORT =
  "This import stopped before the end, so the numbers below cover only the rows handled so far.";

/** Renders the report, or the server's message when it is not available (for example not finished). */
export default function ImportReport({ importId }: Props) {
  const [report, setReport] = useState<ImportReportResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<CsvKind | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await getImportReportImportsImportIdReportGet({
        path: { import_id: importId },
      });
      if (cancelled) return;
      if (result.data) setReport(result.data);
      else setError(errorMessage(result.error, result.response));
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [importId]);

  /** Downloads only the rows of one outcome (the server filters; quarantined and rejected are separate). */
  async function download(type: RowsType) {
    const kind: CsvKind = `${type}-rows`;
    setBusy(kind);
    setDownloadError(null);
    const result = await downloadRowsImportsImportIdDownloadRowsCsvGet({
      path: { import_id: importId },
      query: { type },
      parseAs: "blob" as const,
    });
    setDownloadError(saveCsvResult(result, importId, kind));
    setBusy(null);
  }

  /** A metric box with its CSV icon; the icon title names the file it downloads. */
  function stat(label: string, value: number, type: RowsType, fileName: string): Stat {
    return {
      label,
      value,
      download: {
        title: `Download ${fileName} CSV`,
        disabled: busy !== null,
        onClick: () => void download(type),
      },
    };
  }

  const back = (
    <Link className="button button-secondary" href={`/leads/import/${importId}`}>
      ← Back to import
    </Link>
  );
  if (!report) {
    return error ? (
      <>
        <p role="alert">{error}</p>
        <p>{back}</p>
      </>
    ) : (
      <p>Loading the report…</p>
    );
  }

  return (
    <section aria-labelledby="report-title">
      <h2 id="report-title">Import report</h2>
      <p>
        {report.filename} — <strong>{statusText(report.status)}</strong>
      </p>
      {report.status === "failed" && <p role="alert">{MESSAGE_FAILED_IMPORT}</p>}

      <div className="report-summary">
        <div className="card">
          <h3>Totals</h3>
          <StatGrid
            stats={[
              { label: "Rows received", value: report.received },
              stat("New leads", report.imported, "new", "New"),
              stat("Leads updated", report.updated, "updated", "Updated"),
              stat("Unchanged", report.unchanged, "unchanged", "Unchanged"),
              stat("Possible duplicates", report.duplicates_found, "duplicates", "Duplicates"),
              stat("Quarantined", report.quarantined, "quarantined", "Quarantined"),
              stat("Rejected", report.rejected, "rejected", "Rejected"),
            ]}
          />
        </div>

        <div className="card">
          <h3>Why rows failed</h3>
          {report.failure_reasons.length === 0 ? (
            <p className="muted">No row was rejected or quarantined.</p>
          ) : (
            <table className="data-table reason-table">
              <thead>
                <tr>
                  <th scope="col">Reason</th>
                  <th scope="col">Rows</th>
                </tr>
              </thead>
              <tbody>
                {report.failure_reasons.map((reason) => (
                  <tr key={reason.code}>
                    <td>{reasonText(reason.code)}</td>
                    <td className="num">{reason.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {downloadError && <p role="alert">{downloadError}</p>}

      <h3 className="section-gap">What changed in this import</h3>
      <ImportChangesList importId={importId} back={back} />
    </section>
  );
}
