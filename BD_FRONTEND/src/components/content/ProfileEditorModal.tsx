"use client";

/**
 * The size/industry profile editor modal: form, live preview and version history (T-595).
 *
 * Needed so each profile opens in the shared EditorModal layout. It loads the profile's versions
 * (the same call the old inline history used), shows them newest first, and lets a person pick one
 * to see its saved texts in the preview. Picking a version never touches the form or saves; the
 * form always edits the current version. An admin's "Restore vN" keeps its two-step confirmation
 * and the same restore call; the server still decides who may restore.
 */
import { useState, type ReactNode } from "react";

import { RestoreCell } from "@/components/content/VersionHistory";
import EditorModal from "@/components/ui/EditorModal";
import styles from "@/components/ui/EditorModal.module.css";
import { buildVersionRows, formatDateTime, PROFILE_FIELDS } from "@/lib/content/config";
import type { ConfigVersionListResponse } from "@/lib/content/api";
import { useLoad, type LoadResult } from "@/lib/content/useLoad";

/** The five texts shown in the preview. */
type Texts = Readonly<Record<(typeof PROFILE_FIELDS)[number]["name"], string>>;

/** A selection only counts for the history it was made in; a reload (save, restore) clears it. */
type Selection = Readonly<{ refreshKey: string; number: number }>;

function ChevronIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m3.5 6 4.5 4.5L12.5 6" />
    </svg>
  );
}

/** Read-only card with the five guidance texts, from the live form or a saved version. */
function PreviewCard({
  title,
  meta,
  texts,
}: Readonly<{ title: string; meta: string; texts: Partial<Record<string, unknown>> }>) {
  return (
    <div className={styles.card}>
      <div>
        <p className={styles.cardTitle}>{title}</p>
        <p className={styles.cardMeta}>{meta}</p>
      </div>
      <dl className={styles.fieldList}>
        {PROFILE_FIELDS.map((field) => {
          const value = texts[field.name];
          return (
            <div key={field.name}>
              <dt>{field.label}</dt>
              <dd>
                {typeof value === "string" && value !== "" ? value : <span className="empty-value">Not set</span>}
              </dd>
            </div>
          );
        })}
      </dl>
    </div>
  );
}

/** One version card: radio and name (selects it), date, and a chevron that shows what changed. */
function VersionCard({
  row,
  isCurrent,
  selected,
  busy,
  onSelect,
  onRestore,
}: Readonly<{
  row: ReturnType<typeof buildVersionRows>[number];
  isCurrent: boolean;
  selected: boolean;
  busy: boolean;
  onSelect: () => void;
  onRestore?: (versionNumber: number) => void;
}>) {
  const [expanded, setExpanded] = useState(false);
  const label = `Version ${row.number}${isCurrent ? " (Current)" : ""}`;
  return (
    <li className={`${styles.versionCard} ${selected ? styles.versionCardSelected : ""}`}>
      <div className={styles.versionRow}>
        <button type="button" className={styles.versionPick} role="radio" aria-checked={selected} onClick={onSelect}>
          <span className={`${styles.radio} ${selected ? styles.radioOn : ""}`} aria-hidden="true" />
          <span>
            <span className={styles.versionName}>{label}</span>
            <span className={styles.versionDate}>{formatDateTime(row.createdAt)}</span>
          </span>
        </button>
        <button
          type="button"
          className={`${styles.chevron} ${expanded ? styles.chevronOpen : ""}`}
          aria-expanded={expanded}
          aria-label={`Show changes in version ${row.number}`}
          onClick={() => setExpanded((open) => !open)}
        >
          <ChevronIcon />
        </button>
      </div>
      {expanded && (
        <div className={styles.versionDetails}>
          {row.changes.length === 0 ? (
            <span className="muted">Reset to the default (no text)</span>
          ) : (
            <dl className={styles.fieldList}>
              {row.changes.map((change) => (
                <div key={change.label}>
                  <dt>{change.label}</dt>
                  <dd>{change.value}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      )}
      {onRestore && !isCurrent && selected && (
        <div className={styles.versionActions}>
          <RestoreCell number={row.number} isCurrent={false} busy={busy} onRestore={onRestore} />
        </div>
      )}
    </li>
  );
}

/** Renders the modal; mount it only while the profile's dialog is open. */
export default function ProfileEditorModal({
  profileName,
  groupName,
  draft,
  isAdmin,
  busy,
  form,
  loadVersions,
  historyKey,
  onRestore,
  dismissOnBackdrop,
  onClose,
  footerStart,
  footerEnd,
}: Readonly<{
  profileName: string;
  groupName: string;
  /** The live form texts, shown in the preview when no version is selected. */
  draft: Texts;
  isAdmin: boolean;
  busy: boolean;
  form: ReactNode;
  loadVersions: () => Promise<LoadResult<ConfigVersionListResponse>>;
  historyKey: number;
  /** Present for admins only. */
  onRestore?: (versionNumber: number) => void;
  dismissOnBackdrop: boolean;
  onClose: () => void;
  footerStart?: ReactNode;
  footerEnd: ReactNode;
}>) {
  const refreshKey = String(historyKey);
  const { data, error, loading } = useLoad(loadVersions, refreshKey);
  const [selection, setSelection] = useState<Selection | null>(null);

  const versions = data?.versions ?? [];
  const rows = buildVersionRows(versions);
  // No restore info from the server: treat the newest version as the live one.
  const currentNumber = data?.current_version ?? versions[0]?.version_number ?? null;
  const picked = selection?.refreshKey === refreshKey ? selection.number : null;
  const pickedVersion = picked === null || picked === currentNumber ? undefined : versions.find((v) => v.version_number === picked);

  const preview = pickedVersion ? (
    <PreviewCard
      title={profileName}
      meta={`Version ${pickedVersion.version_number} · ${formatDateTime(pickedVersion.created_at)} (saved)`}
      texts={pickedVersion.snapshot}
    />
  ) : (
    <PreviewCard
      title={profileName}
      meta={isAdmin ? "Live values as you type" : "Current saved values"}
      texts={draft}
    />
  );

  const history = (
    <>
      {loading && <p aria-live="polite">Loading history…</p>}
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {!loading && !error && rows.length === 0 && <p>No changes yet: this is still the original default.</p>}
      {rows.length > 0 && (
        <ul className={styles.versionList} role="radiogroup" aria-label="Versions">
          {rows.map((row) => {
            const isCurrent = row.number === currentNumber;
            return (
              <VersionCard
                key={row.number}
                row={row}
                isCurrent={isCurrent}
                selected={isCurrent ? pickedVersion === undefined : picked === row.number}
                busy={busy}
                onSelect={() => setSelection(isCurrent ? null : { refreshKey, number: row.number })}
                onRestore={onRestore}
              />
            );
          })}
        </ul>
      )}
      <p className={styles.infoBox}>Click on a version to view its content in the preview.</p>
    </>
  );

  return (
    <EditorModal
      title={profileName}
      description={groupName}
      closeLabel="Close"
      onClose={onClose}
      dismissOnBackdrop={dismissOnBackdrop}
      form={form}
      preview={preview}
      history={history}
      footerStart={footerStart}
      footerEnd={footerEnd}
    />
  );
}
