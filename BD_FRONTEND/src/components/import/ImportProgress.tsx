"use client";

/**
 * Progress and result view of a running or finished import (task M2-A4 UI; D-050, D-075).
 *
 * Needed so the uploader sees how far a large import is instead of a frozen page. It asks the
 * server for the counters every few seconds until the import is finished and shows them as the
 * server reports them (nothing is calculated here). As soon as the import is finished (completed
 * or failed) the full import report is shown in its place (T-271); the separate unmatched-owner
 * assignment panel remains independently gated.
 *
 * While running it is a dashboard (T-200): header, main card with the bar, four tiles, the counters
 * and file details, and an activity timeline. Completed %, Remaining and the time estimate are
 * derived here for display only, from counters the server already returns.
 */
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import "@/lib/api-client";
import { getImportProgressImportsImportIdProgressGet } from "@/lib/api/sdk.gen";
import type { ImportProgressResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import { POLL_INTERVAL_MS, statusText } from "@/lib/import/progress";

import ImportReport from "@/components/import/ImportReport";
import * as Icons from "@/components/import/ImportProgressIcons";
import styles from "@/components/import/importProgress.module.css";
import UnmatchedOwnersPanel from "@/components/import/UnmatchedOwnersPanel";

type Props = Readonly<{
  importId: string;
  canAssign: boolean;
  /** Details of the import record, when the host has them (the progress response has none). */
  filename?: string;
  uploadedAt?: string;
  worksheet?: string | null;
  defaultCountry?: string | null;
}>;

/** Where the round back arrow goes: the upload page (the same target as "Leave without importing"). */
const UPLOAD_PAGE = "/leads/import";

// Feature flag: the "Leads without an owner" section is hidden, not removed (T-177).
const SHOW_UNMATCHED_OWNERS_UI = false;

/** Colour tone of the status line: blue while running, green when completed, red when failed. */
function toneClass(status: ImportProgressResponse["status"]): string {
  if (status === "completed") return styles.toneDone;
  if (status === "failed") return styles.toneFailed;
  return styles.toneRunning;
}

/** "Dec 14, 2026 · 03:24 PM" for a valid timestamp; null when it is missing or unreadable. */
function formatDateTime(value: string | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const day = date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  const time = date.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" });
  return `${day} \u2022 ${time}`;
}

/** Readable remaining-time text from seconds, e.g. "~ 6 min". */
function formatEstimate(seconds: number): string {
  if (seconds < 60) return "< 1 min";
  if (seconds < 3600) return `~ ${Math.round(seconds / 60)} min`;
  return `~ ${Math.round(seconds / 360) / 10} h`;
}

/** One summary tile: tinted card with a round icon, the number and its label. */
function Tile({
  tone,
  icon,
  value,
  label,
}: Readonly<{ tone: string; icon: ReactNode; value: string; label: string }>) {
  return (
    <li className={`${styles.tile} ${tone}`}>
      <span className={styles.tileIcon}>{icon}</span>
      <p className={styles.tileValue}>{value}</p>
      <p className={styles.tileLabel}>{label}</p>
    </li>
  );
}

/** One label/value row with an icon, used by the two lower cards. */
function InfoRow({
  icon,
  label,
  value,
}: Readonly<{ icon: ReactNode; label: string; value: string }>) {
  return (
    <li className={styles.infoItem}>
      <span className={styles.infoIcon}>{icon}</span>
      <span className={styles.infoLabel}>{label}</span>
      <span className={styles.infoValue}>{value}</span>
    </li>
  );
}

/** One step of the activity timeline; `state` picks the marker (done, current or pending). */
function TimelineStep({
  name,
  detail,
  state,
  final,
}: Readonly<{
  name: string;
  detail?: string | null;
  state: "done" | "current" | "pending";
  final?: boolean;
}>) {
  const marker =
    state === "done"
      ? `${styles.marker} ${final ? styles.markerDoneFinal : styles.markerDone}`
      : state === "current"
        ? `${styles.marker} ${styles.markerCurrent}`
        : styles.marker;
  return (
    <li className={`${styles.step}${state === "pending" ? ` ${styles.stepPending}` : ""}`}>
      <span className={marker}>{state === "done" && <Icons.CheckIcon size={14} />}</span>
      <div>
        <p className={styles.stepName}>{name}</p>
        {detail && <p className={styles.stepDetail}>{detail}</p>}
      </div>
    </li>
  );
}

/** Renders progress, completed-import summaries and the separately gated owner panel. */
export default function ImportProgress({
  importId,
  canAssign,
  filename,
  uploadedAt,
  worksheet,
  defaultCountry,
}: Props) {
  const [progress, setProgress] = useState<ImportProgressResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Remaining seconds, estimated from how fast `received` grew since this page saw the import first.
  const [etaSeconds, setEtaSeconds] = useState<number | null>(null);
  const firstSample = useRef<{ at: number; received: number } | null>(null);

  // Poll until the server says the import is finished. A failed poll keeps the last numbers,
  // shows the problem and tries again on the next tick (a short outage must not end the page).
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function poll() {
      const result = await getImportProgressImportsImportIdProgressGet({
        path: { import_id: importId },
      });
      if (cancelled) return;
      if (result.data) {
        setProgress(result.data);
        setError(null);
        const { received, row_count: total } = result.data;
        const first = firstSample.current;
        if (!first) {
          firstSample.current = { at: Date.now(), received };
        } else if (received > first.received && total > received) {
          const rate = (received - first.received) / ((Date.now() - first.at) / 1000);
          if (rate > 0) setEtaSeconds((total - received) / rate);
        }
        if (result.data.finished) return;
      } else {
        setError(errorMessage(result.error, result.response));
      }
      timer = setTimeout(() => void poll(), POLL_INTERVAL_MS);
    }
    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [importId]);

  if (!progress) {
    return error ? <p role="alert">{error}</p> : <p>Loading the import…</p>;
  }

  // Finished (completed or failed): the full report replaces the progress card at once, so the
  // user never has to click through to it (T-271). It fetches its own data when it mounts and
  // explains a failed import itself.
  if (progress.finished) {
    return (
      <>
        <ImportReport importId={importId} inline />
        {/* Hidden for now (T-177): the owner-assignment panel and its backend stay intact. Set
            SHOW_UNMATCHED_OWNERS_UI to true to bring the "Leads without an owner" section back. */}
        {SHOW_UNMATCHED_OWNERS_UI && progress.status === "completed" && canAssign && (
          <UnmatchedOwnersPanel importId={importId} />
        )}
      </>
    );
  }

  const total = progress.row_count;
  const totalKnown = total > 0;
  const processed = progress.received;
  const percent = totalKnown ? Math.min(100, Math.round((processed / total) * 100)) : null;
  const remaining = totalKnown ? Math.max(0, total - processed) : null;
  const started = progress.status === "processing";
  const uploadedText = formatDateTime(uploadedAt);
  // Only details the import record really has become rows (nothing is invented).
  const configRows: { icon: ReactNode; label: string; value: string }[] = [];
  if (filename) configRows.push({ icon: <Icons.FileIcon />, label: "File name", value: filename });
  if (worksheet) configRows.push({ icon: <Icons.SheetIcon />, label: "Worksheet", value: worksheet });
  if (defaultCountry) {
    configRows.push({ icon: <Icons.GlobeIcon />, label: "Default country", value: defaultCountry });
  }
  const qualityRows = [
    { icon: <Icons.PlusIcon />, label: "New leads", value: progress.imported },
    { icon: <Icons.RefreshIcon />, label: "Leads updated", value: progress.updated },
    { icon: <Icons.EqualIcon />, label: "Unchanged", value: progress.unchanged },
    { icon: <Icons.CopyIcon />, label: "Possible duplicates", value: progress.duplicates_found },
    { icon: <Icons.WarningIcon />, label: "Quarantined", value: progress.quarantined },
    { icon: <Icons.BanIcon />, label: "Rejected", value: progress.rejected },
  ];

  return (
    <section aria-labelledby="progress-title" className={styles.page}>
      <header className={styles.header}>
        <Link className={styles.back} href={UPLOAD_PAGE} aria-label="Back to import">
          <Icons.ArrowLeftIcon />
        </Link>
        <div>
          <h2 id="progress-title" className={styles.title}>
            Import progress
          </h2>
          <p className={styles.subtitle}>
            Please wait while your data is being imported. This may take a few minutes.
          </p>
        </div>
      </header>

      <div className={styles.columns}>
        <div className={styles.main}>
          <div className={styles.card}>
            <div className={styles.statusRow}>
              <div className={styles.statusLeft}>
                <span className={styles.iconTile}>
                  <Icons.CloudUploadIcon size={40} />
                </span>
                <div>
                  <p className={`${styles.statusLine} ${toneClass(progress.status)}`}>
                    <span className={styles.dot} aria-hidden="true" />
                    <span>
                      <span className="visually-hidden">Status: </span>
                      {statusText(progress.status)}
                    </span>
                  </p>
                  {started && (
                    <p className={styles.statusHint}>Processing your file and updating records</p>
                  )}
                </div>
              </div>
            </div>

            <div className={styles.barRow}>
              <div
                className={styles.track}
                role="progressbar"
                aria-label="Import progress"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={percent ?? undefined}
                aria-valuetext={percent === null ? "In progress" : `${percent}%`}
              >
                {percent === null ? (
                  <div className={styles.indeterminate} />
                ) : (
                  <div className={styles.fill} style={{ width: `${percent}%` }} />
                )}
              </div>
              <span className={styles.percent}>{percent === null ? "-" : `${percent}%`}</span>
            </div>
            <p className={styles.rowsText}>
              {processed} of {total} rows processed
            </p>
            {error && (
              <p role="alert" className={styles.alert}>
                {error}
              </p>
            )}
          </div>

          <ul className={styles.tiles} aria-label="Import summary">
            <Tile
              tone={styles.tileBlue}
              icon={<Icons.DatabaseIcon />}
              value={percent === null ? "-" : `${percent}%`}
              label="Completed"
            />
            <Tile
              tone={styles.tileGreen}
              icon={<Icons.CheckCircleIcon />}
              value={processed.toLocaleString()}
              label="Processed"
            />
            <Tile
              tone={styles.tilePurple}
              icon={<Icons.HourglassIcon />}
              value={remaining === null ? "-" : remaining.toLocaleString()}
              label="Remaining"
            />
            <Tile
              tone={styles.tileAmber}
              icon={<Icons.ClockIcon />}
              value={etaSeconds === null ? "-" : formatEstimate(etaSeconds)}
              label="Estimated time"
            />
          </ul>

          <div className={styles.infoCards}>
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>
                <span className={styles.cardTitleIcon}>
                  <Icons.ShieldCheckIcon />
                </span>
                Data Quality
              </h3>
              <ul className={styles.infoList}>
                {qualityRows.map((row) => (
                  <InfoRow
                    key={row.label}
                    icon={row.icon}
                    label={row.label}
                    value={row.value.toLocaleString()}
                  />
                ))}
              </ul>
            </div>
            {configRows.length > 0 && (
              <div className={styles.card}>
                <h3 className={styles.cardTitle}>
                  <span className={styles.cardTitleIcon}>
                    <Icons.GearIcon />
                  </span>
                  Import Configuration
                </h3>
                <ul className={styles.infoList}>
                  {configRows.map((row) => (
                    <InfoRow key={row.label} icon={row.icon} label={row.label} value={row.value} />
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>

        <aside className={styles.side}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>
              <span className={styles.cardTitleIcon}>
                <Icons.ActivityIcon />
              </span>
              Import Activity
            </h3>
            <ol className={styles.timeline}>
              <TimelineStep name="File Uploaded" detail={uploadedText} state="done" />
              <TimelineStep name="Import Started" state={started ? "done" : "pending"} />
              <TimelineStep
                name="Processing Records"
                detail={started ? `${processed.toLocaleString()} rows completed` : null}
                state={started ? "current" : "pending"}
              />
              <TimelineStep name="Import Complete" detail="Pending..." state="pending" />
            </ol>
          </div>
          <div className={styles.note}>
            <p className={styles.noteTitle}>
              <Icons.InfoIcon />
              Good to know!
            </p>
            <ul className={styles.noteList}>
              <li>Import continues in the background.</li>
              <li>You can safely navigate away.</li>
              <li>You can review results after completion.</li>
            </ul>
          </div>
        </aside>
      </div>
    </section>
  );
}
