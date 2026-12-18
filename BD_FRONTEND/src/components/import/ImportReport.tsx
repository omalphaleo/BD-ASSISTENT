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
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { listDuplicatesDuplicatesGet, listQuarantineQuarantineGet } from "@/lib/api-client";
import {
  downloadRowsImportsImportIdDownloadRowsCsvGet,
  getImportReportImportsImportIdReportGet,
} from "@/lib/api/sdk.gen";
import type { ImportReportResponse, ImportStatus } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import { reasonText, saveCsvResult, type CsvKind, type RowsType } from "@/lib/import/report";
import StatGrid, { type Stat } from "@/components/import/StatGrid";
import { statusText } from "@/lib/import/progress";
import * as Icons from "@/components/import/ImportProgressIcons";
import progressStyles from "@/components/import/importProgress.module.css";
import styles from "@/components/import/importReport.module.css";

import ImportChangesList from "@/components/import/ImportChangesList";
import DuplicatesScreen from "@/components/quality/DuplicatesScreen";
import QuarantineScreen from "@/components/quality/QuarantineScreen";

/** `inline`: shown on the import's own page right after it finishes (T-271), so no "Back to import" link. */
type Props = Readonly<{ importId: string; inline?: boolean }>;

type CardView = "report" | "quarantined" | "updated" | "duplicates";

// Heading of each card's list; the file name and the count follow it.
const CARD_VIEW_TITLE: Record<Exclude<CardView, "report">, string> = {
  quarantined: "Quarantined",
  updated: "Leads updated",
  duplicates: "Possible duplicates",
};

const MESSAGE_FAILED_IMPORT =
  "This import stopped before the end, so the numbers below cover only the rows handled so far.";

/** Pill class and icon for the status next to the file name: green completed, red failed, blue running. */
function pillClass(status: ImportStatus): string {
  if (status === "completed") return styles.pillOk;
  if (status === "failed") return styles.pillFailed;
  if (status === "processing") return styles.pillRunning;
  return styles.pillNeutral;
}

/** Renders the report, or the server's message when it is not available (for example not finished). */
export default function ImportReport({ importId, inline = false }: Props) {
  const router = useRouter();
  const [report, setReport] = useState<ImportReportResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<CsvKind | null>(null);
  // "report" is the normal page; the others list only this import's rows of that outcome (T-222).
  const [view, setView] = useState<CardView>("report");
  // Rows and pairs of this import still waiting; null until known (the card then shows the
  // report's own figure). They drop as the user works through the lists.
  const [openQuarantined, setOpenQuarantined] = useState<number | null>(null);
  const [openDuplicates, setOpenDuplicates] = useState<number | null>(null);

  const refreshOpenQuarantined = useCallback(async () => {
    const result = await listQuarantineQuarantineGet({
      query: { status: "open", import_id: importId, limit: 1, offset: 0 },
    });
    if (result.data) setOpenQuarantined(result.data.total);
  }, [importId]);

  const refreshOpenDuplicates = useCallback(async () => {
    const result = await listDuplicatesDuplicatesGet({
      query: { status: "all", import_id: importId, limit: 1, offset: 0 },
    });
    if (result.data) setOpenDuplicates(result.data.total);
  }, [importId]);

  useEffect(() => {
    let cancelled = false;
    async function loadOpenCount() {
      const result = await listQuarantineQuarantineGet({
        query: { status: "open", import_id: importId, limit: 1, offset: 0 },
      });
      if (!cancelled && result.data) setOpenQuarantined(result.data.total);
    }
    async function loadOpenDuplicates() {
      const result = await listDuplicatesDuplicatesGet({
        query: { status: "all", import_id: importId, limit: 1, offset: 0 },
      });
      if (!cancelled && result.data) setOpenDuplicates(result.data.total);
    }
    void loadOpenCount();
    void loadOpenDuplicates();
    return () => {
      cancelled = true;
    };
  }, [importId]);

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

  /** Makes a card open its own list; a card at 0 is disabled by StatGrid and never opens. */
  function withOpen(card: Stat, target: Exclude<CardView, "report">, title: string): Stat {
    return { ...card, open: { title, onClick: () => setView(target) } };
  }

  /**
   * Cards with no list screen (New leads, Unchanged, Rejected) link to their CSV instead, the same
   * file as the corner icon (T-258). A card at 0 is disabled by StatGrid, so its link never fires.
   */
  function withDownloadLink(card: Stat, type: RowsType, fileName: string): Stat {
    return {
      ...card,
      open: {
        title: `Open ${fileName.toLowerCase()} leads`,
        onClick: () => router.push(`/leads?import_id=${importId}&outcome=${type}`),
      },
      download: {
        title: `Download the ${fileName.toLowerCase()} rows as CSV`,
        onClick: () => {
          if (busy === null) void download(type);
        },
      },
    };
  }

  // Inline, this already is the import's page, so the link would only reload it.
  const back = inline ? null : (
    <Link className="button button-secondary" href={`/leads/import/${importId}`}>
      ← Back to import
    </Link>
  );
  if (!report) {
    return error ? (
      <>
        <p role="alert">{error}</p>
        {back && <p>{back}</p>}
      </>
    ) : (
      <p>Loading the report…</p>
    );
  }

  if (view !== "report") {
    const counts: Record<Exclude<CardView, "report">, number> = {
      quarantined: openQuarantined ?? report.quarantined,
      updated: report.updated,
      duplicates: openDuplicates ?? report.duplicates_found,
    };
    const title = `${CARD_VIEW_TITLE[view]} from ${report.filename}: ${counts[view].toLocaleString()}`;
    const heading = <h2 id="report-card-title">{title}</h2>;
    return (
      <section className="fit-page" aria-labelledby="report-card-title">
        <p>
          <button className="button button-secondary" type="button" onClick={() => setView("report")}>
            ← Back to import report
          </button>
        </p>
        {view === "quarantined" && (
          <QuarantineScreen
            importId={importId}
            onChanged={() => void refreshOpenQuarantined()}
            heading={heading}
          />
        )}
        {view === "duplicates" && (
          <DuplicatesScreen
            importId={importId}
            onChanged={() => void refreshOpenDuplicates()}
            heading={heading}
          />
        )}
        {view === "updated" && (
          <>
            {heading}
            <ImportChangesList importId={importId} fit />
          </>
        )}
      </section>
    );
  }

  return (
    <section aria-labelledby="report-title" className={styles.page}>
      <header className={progressStyles.header}>
        {/* The arrow reuses the page's back target; inline there is no such target. */}
        {!inline && (
          <Link
            className={progressStyles.back}
            href={`/leads/import/${importId}`}
            aria-label="Back to import"
          >
            <Icons.ArrowLeftIcon />
          </Link>
        )}
        <div>
          <h2 id="report-title" className={progressStyles.title}>
            Import report
          </h2>
          <p className={styles.fileLine}>
            <span>{report.filename} —</span>
            <strong className={`${styles.pill} ${pillClass(report.status)}`}>
              {report.status === "completed" && <Icons.CheckCircleIcon size={16} />}
              <span>{statusText(report.status)}</span>
            </strong>
          </p>
        </div>
      </header>
      {report.status === "failed" && <p role="alert">{MESSAGE_FAILED_IMPORT}</p>}

      <div className={styles.columns}>
        <div className={styles.card}>
          <div className={styles.cardHead}>
            <h3 className={styles.cardTitle}>Totals</h3>
          </div>
          <StatGrid
            stats={[
              {
                label: "Rows received",
                value: report.received,
                icon: <Icons.DatabaseIcon size={24} />,
                tone: "blue",
              },
              {
                ...withDownloadLink(stat("New leads", report.imported, "new", "New"), "new", "New"),
                icon: <Icons.PeopleIcon size={24} />,
                tone: "green",
              },
              {
                ...withOpen(
                  stat("Leads updated", report.updated, "updated", "Updated"),
                  "updated",
                  "Show the leads this import updated",
                ),
                icon: <Icons.RefreshIcon size={24} />,
                tone: "purple",
              },
              {
                ...withDownloadLink(
                  stat("Unchanged", report.unchanged, "unchanged", "Unchanged"),
                  "unchanged",
                  "Unchanged",
                ),
                icon: <Icons.EqualIcon size={24} />,
                tone: "neutral",
              },
              {
                ...withOpen(
                  stat(
                    "Possible duplicates",
                    openDuplicates ?? report.duplicates_found,
                    "duplicates",
                    "Duplicates",
                  ),
                  "duplicates",
                  "Show the possible duplicates of this import",
                ),
                icon: <Icons.CopyIcon size={24} />,
                tone: "neutral",
              },
              {
                ...withOpen(
                  stat(
                    "Quarantined",
                    openQuarantined ?? report.quarantined,
                    "quarantined",
                    "Quarantined",
                  ),
                  "quarantined",
                  "Show the quarantined rows of this import",
                ),
                icon: <Icons.WarningIcon size={24} />,
                tone: "amber",
              },
              {
                ...withDownloadLink(
                  stat("Rejected", report.rejected, "rejected", "Rejected"),
                  "rejected",
                  "Rejected",
                ),
                icon: <Icons.XIcon size={24} />,
                tone: "teal",
              },
            ]}
          />
        </div>

        <div className={styles.card}>
          <div className={styles.cardHead}>
            <h3 className={styles.cardTitle}>
              <span className={styles.warnCircle} aria-hidden="true">
                <Icons.WarningIcon />
              </span>
              Why rows failed
            </h3>
            {/* The quarantine list of this import is the one existing place that lists failed rows. */}
            {(openQuarantined ?? report.quarantined) > 0 && (
              <button type="button" className={styles.viewAll} onClick={() => setView("quarantined")}>
                View all
                <Icons.ArrowRightIcon size={16} />
              </button>
            )}
          </div>
          {report.failure_reasons.length === 0 ? (
            <p className="muted">No row was rejected or quarantined.</p>
          ) : (
            <table className={styles.reasons}>
              <thead>
                <tr>
                  <th scope="col">Reason</th>
                  <th scope="col">Rows</th>
                </tr>
              </thead>
              <tbody>
                {report.failure_reasons.map((reason) => (
                  <tr key={reason.code}>
                    <td>
                      <div className={styles.reasonCell}>
                        <span className={styles.reasonIcon} aria-hidden="true">
                          <Icons.MailIcon size={16} />
                        </span>
                        <span>{reasonText(reason.code)}</span>
                      </div>
                    </td>
                    <td className={styles.count}>{reason.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {downloadError && <p role="alert">{downloadError}</p>}

      {/* The per-lead changes list is no longer on the report (T-254); "Leads updated" opens it. */}
      {back && <p>{back}</p>}
    </section>
  );
}
