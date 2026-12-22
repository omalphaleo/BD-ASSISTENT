"use client";

/**
 * The "Sources" tab of the Knowledge base page (task T-610): documents and texts and their state.
 *
 * Needed so an admin can see whether each added source was processed (uploaded, extracting,
 * chunked, ready or failed), how many chunks and waiting proof points it produced, retry a failed
 * one and retire one (optionally also retiring the items already approved from it). While any
 * source is still being processed the list reloads every few seconds, quietly, and stops when none
 * is. The server owns every state and rule; this screen sends the click and shows the answer.
 *
 * T-613: website sources also show their start address, the page counts and the progress or cap
 * note, and offer Re-sync (read only new or changed pages again, behind a confirm step) and Pages
 * (the list of pages and what happened to each). Polling covers them with the same status rule.
 *
 * T-616: a source that finishes while the admin is watching raises one "Imported <name>" toast with
 * the number of proof points waiting for review (never again on later polls), and every row has a
 * Delete button: a confirm step with an optional "also delete approved proof points" box, then a
 * permanent delete by the server, which refuses (409) while the source is still being processed.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import styles from "./KnowledgeSources.module.css";

import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import Checkbox from "@/components/ui/Checkbox";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import DataTable, { type Column } from "@/components/ui/DataTable";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import { useToast } from "@/components/ui/Toast";
import KnowledgePagesDialog from "@/components/content/KnowledgePagesDialog";
import { formatDateTime } from "@/lib/content/config";
import {
  deleteKnowledgeSourceKnowledgeSourcesSourceIdDelete,
  describeActionFailure,
  describeDeleted,
  describeImported,
  describePageCounts,
  isSourceInProgress,
  listKnowledgeSourcesKnowledgeSourcesGet,
  listUsersUsersGet,
  retireKnowledgeSourceKnowledgeSourcesSourceIdRetirePost,
  resyncKnowledgeSourceKnowledgeSourcesSourceIdResyncPost,
  retryKnowledgeSourceKnowledgeSourcesSourceIdRetryPost,
  SOURCE_POLL_MS,
  SOURCE_STATUS,
  SOURCE_TYPE_LABEL,
  type SourceResponse,
} from "@/lib/content/knowledgeSources";
import { describeContentFailure } from "@/lib/content/messages";

/** Renders the sources table with Retry, Retire and, for websites, Re-sync and Pages. */
export default function KnowledgeSourcesPanel({
  refreshKey,
  highlightId,
  onChanged,
}: Readonly<{
  /** A change reloads the list (a source was just added). */
  refreshKey: number;
  /** A source to mark (the "Already added" link target). */
  highlightId: string | null;
  /** Called when the list changed in a way that affects the waiting count. */
  onChanged: () => void;
}>) {
  const notify = useToast();
  const [sources, setSources] = useState<SourceResponse[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [userNames, setUserNames] = useState<Record<string, string>>({});
  const [retiring, setRetiring] = useState<SourceResponse | null>(null);
  const [resyncing, setResyncing] = useState<SourceResponse | null>(null);
  const [viewingPages, setViewingPages] = useState<SourceResponse | null>(null);
  const [alsoItems, setAlsoItems] = useState(false);
  const [deleting, setDeleting] = useState<SourceResponse | null>(null);
  const [alsoDeleteItems, setAlsoDeleteItems] = useState(false);
  // The last status seen per source, so "Imported" is announced once, on the change to ready.
  const lastStatus = useRef<Map<string, SourceResponse["status"]>>(new Map());
  const [busy, setBusy] = useState(false);
  const wasInProgress = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  /** Loads the list. A quiet (polling) load never shows the loading state or hides the table. */
  const load = useCallback(async (quiet: boolean) => {
    if (!quiet) setError(null);
    const result = await listKnowledgeSourcesKnowledgeSourcesGet();
    if (!mounted.current) return;
    if (result.data) {
      setSources(result.data.items);
      setError(null);
    } else if (!quiet) {
      setError(describeContentFailure(result.response?.status, result.error));
    }
  }, []);

  useEffect(() => {
    // The setter runs after the awaited call, not synchronously inside the effect.
    void load(false);
  }, [load, refreshKey]);

  // Names for the "Uploaded by" column; a failure just leaves the dash.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const result = await listUsersUsersGet();
      if (cancelled || !result.data) return;
      const map: Record<string, string> = {};
      for (const user of result.data) map[user.id] = user.name ?? user.email;
      setUserNames(map);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const inProgress = (sources ?? []).some((source) => isSourceInProgress(source.status));

  // Poll while any source is being processed; stop when none is.
  useEffect(() => {
    if (!inProgress) return;
    const timer = window.setInterval(() => void load(true), SOURCE_POLL_MS);
    return () => window.clearInterval(timer);
  }, [inProgress, load]);

  useEffect(() => {
    if (sources === null) return;
    for (const source of sources) {
      const before = lastStatus.current.get(source.id);
      if (before !== undefined && isSourceInProgress(before) && source.status === "ready") {
        notify(describeImported(source.name, source.counts.pending_review));
      }
      lastStatus.current.set(source.id, source.status);
    }
  }, [sources, notify]);

  // When processing finishes, new proof points may be waiting: refresh the count once.
  useEffect(() => {
    if (wasInProgress.current && !inProgress) onChanged();
    wasInProgress.current = inProgress;
  }, [inProgress, onChanged]);

  async function retry(source: SourceResponse) {
    setBusy(true);
    const result = await retryKnowledgeSourceKnowledgeSourcesSourceIdRetryPost({
      path: { source_id: source.id },
    });
    setBusy(false);
    if (!result.data) {
      notify(describeActionFailure(result.response?.status, result.error), "error");
      if (result.response?.status === 404 || result.response?.status === 409) void load(false);
      return;
    }
    notify("Retrying. The source is being processed again.");
    void load(false);
  }

  async function confirmResync(source: SourceResponse) {
    setBusy(true);
    const result = await resyncKnowledgeSourceKnowledgeSourcesSourceIdResyncPost({
      path: { source_id: source.id },
    });
    setBusy(false);
    setResyncing(null);
    if (!result.data) {
      notify(describeActionFailure(result.response?.status, result.error), "error");
      if (result.response?.status === 404 || result.response?.status === 409) void load(false);
      return;
    }
    notify("Re-sync started. Only new or changed pages are read again.");
    void load(false);
  }

  async function confirmDelete(source: SourceResponse) {
    setBusy(true);
    const result = await deleteKnowledgeSourceKnowledgeSourcesSourceIdDelete({
      path: { source_id: source.id },
      query: { delete_approved_items: alsoDeleteItems },
    });
    setBusy(false);
    setDeleting(null);
    setAlsoDeleteItems(false);
    if (!result.data) {
      notify(describeActionFailure(result.response?.status, result.error), "error");
      if (result.response?.status === 404 || result.response?.status === 409) void load(false);
      return;
    }
    notify(describeDeleted(source.name, result.data));
    void load(false);
    onChanged();
  }

  async function confirmRetire(source: SourceResponse) {
    setBusy(true);
    const result = await retireKnowledgeSourceKnowledgeSourcesSourceIdRetirePost({
      path: { source_id: source.id },
      body: { retire_approved_items: alsoItems },
    });
    setBusy(false);
    setRetiring(null);
    setAlsoItems(false);
    if (!result.data) {
      notify(describeActionFailure(result.response?.status, result.error), "error");
      if (result.response?.status === 404 || result.response?.status === 409) void load(false);
      return;
    }
    const { candidates_retired: released, items_retired: items } = result.data;
    notify(
      `Source retired. ${released} undecided proof point${released === 1 ? "" : "s"} released` +
        (items > 0 ? `, ${items} approved item${items === 1 ? "" : "s"} retired.` : "."),
    );
    void load(false);
    onChanged();
  }

  /** The Delete button of a row; the server refuses while the source is being processed. */
  function deleteButton(source: SourceResponse) {
    return (
      <Button
        size="sm"
        disabled={busy}
        aria-label={`Delete ${source.name}`}
        onClick={() => {
          setAlsoDeleteItems(false);
          setDeleting(source);
        }}
      >
        Delete
      </Button>
    );
  }

  const columns: readonly Column<SourceResponse>[] = [
    {
      key: "name",
      header: "Name",
      cell: (source) => (
        <>
          <strong>{source.name}</strong>
          {source.source_type === "website" && source.start_url && (
            <span className={`field-hint ${styles.startUrl}`} title={source.start_url}>
              {source.start_url}
            </span>
          )}
        </>
      ),
    },
    {
      key: "type",
      header: "Type",
      cell: (source) => SOURCE_TYPE_LABEL[source.source_type],
    },
    {
      key: "status",
      header: "Status",
      cell: (source) => (
        <>
          {source.retired_at ? (
            <Badge tone="neutral">Retired</Badge>
          ) : (
            <Badge tone={SOURCE_STATUS[source.status].tone}>{SOURCE_STATUS[source.status].label}</Badge>
          )}
          {source.status === "failed" && source.error_message && (
            <p className="field-hint" role="alert">
              {source.error_message}
            </p>
          )}
          {source.source_type === "website" && describePageCounts(source.page_counts).length > 0 && (
            <p className={`field-hint ${styles.pageCounts}`}>
              {describePageCounts(source.page_counts).map((part) => (
                <span key={part}>{part}</span>
              ))}
            </p>
          )}
          {source.note &&
            (source.source_type === "website" ? (
              <p className={`field-hint ${styles.sourceNote}`}>{source.note}</p>
            ) : (
              <p className="field-hint">{source.note}</p>
            ))}
        </>
      ),
    },
    { key: "chunks", header: "Chunks", align: "right", cell: (source) => source.chunk_count },
    {
      key: "waiting",
      header: "Waiting",
      align: "right",
      cell: (source) => source.counts.pending_review,
    },
    {
      key: "by",
      header: "Uploaded by",
      cell: (source) => (source.created_by ? (userNames[source.created_by] ?? "—") : "—"),
    },
    { key: "date", header: "Date", cell: (source) => formatDateTime(source.created_at) },
    {
      key: "actions",
      header: "Actions",
      cell: (source) =>
        source.retired_at ? (
          <div className={styles.rowActions}>{deleteButton(source)}</div>
        ) : (
          <div className={styles.rowActions}>
            {source.status === "failed" && (
              <Button
                size="sm"
                disabled={busy}
                aria-label={`Retry ${source.name}`}
                onClick={() => void retry(source)}
              >
                Retry
              </Button>
            )}
            {source.source_type === "website" && (
              <>
                {!isSourceInProgress(source.status) && (
                  <Button
                    size="sm"
                    disabled={busy}
                    aria-label={`Re-sync ${source.name}`}
                    onClick={() => setResyncing(source)}
                  >
                    Re-sync
                  </Button>
                )}
                <Button
                  size="sm"
                  aria-label={`Pages of ${source.name}`}
                  onClick={() => setViewingPages(source)}
                >
                  Pages
                </Button>
              </>
            )}
            <Button
              size="sm"
              disabled={busy}
              aria-label={`Retire ${source.name}`}
              onClick={() => {
                setAlsoItems(false);
                setRetiring(source);
              }}
            >
              Retire
            </Button>
            {deleteButton(source)}
          </div>
        ),
    },
  ];

  if (error && sources === null) return <ErrorState message={error} onRetry={() => void load(false)} />;

  return (
    <div>
      <DataTable
        caption="Knowledge sources"
        columns={columns}
        rows={sources ?? []}
        rowId={(source) => source.id}
        loading={sources === null}
        noun={["source", "sources"]}
        rowClassName={(source) => (source.id === highlightId ? styles.highlight : undefined)}
        empty={
          <EmptyState
            title="No sources yet."
            description="Use Add to upload a document or import your website."
          />
        }
      />
      {resyncing && (
        <ConfirmDialog
          title={`Re-sync ${resyncing.name}?`}
          confirmLabel="Re-sync"
          busy={busy}
          onCancel={() => setResyncing(null)}
          onConfirm={() => void confirmResync(resyncing)}
        >
          <p>Only new or changed pages are read again. Pages that disappeared are flagged, not removed.</p>
        </ConfirmDialog>
      )}
      {viewingPages && (
        <KnowledgePagesDialog
          sourceId={viewingPages.id}
          sourceName={viewingPages.name}
          onClose={() => setViewingPages(null)}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.name} permanently?`}
          confirmLabel="Delete source"
          busy={busy}
          onCancel={() => setDeleting(null)}
          onConfirm={() => void confirmDelete(deleting)}
        >
          <p>
            This removes the source, its extracted text and its proof points from the database. This
            cannot be undone.
          </p>
          <Checkbox checked={alsoDeleteItems} onChange={(event) => setAlsoDeleteItems(event.target.checked)}>
            Also delete approved proof points from this source
          </Checkbox>
          <p className="field-hint">
            Approved proof points already used in a campaign draft are retired instead of deleted.
          </p>
        </ConfirmDialog>
      )}
      {retiring && (
        <ConfirmDialog
          title={`Retire ${retiring.name}?`}
          confirmLabel="Retire source"
          tone="warning"
          busy={busy}
          onCancel={() => setRetiring(null)}
          onConfirm={() => void confirmRetire(retiring)}
        >
          <p>
            Retiring cannot be undone. Proof points of this source that nobody has decided on are
            released. Items already approved stay in use unless you tick the box below.
          </p>
          <Checkbox checked={alsoItems} onChange={(event) => setAlsoItems(event.target.checked)}>
            Also retire proof points already approved from this source
          </Checkbox>
        </ConfirmDialog>
      )}
    </div>
  );
}
