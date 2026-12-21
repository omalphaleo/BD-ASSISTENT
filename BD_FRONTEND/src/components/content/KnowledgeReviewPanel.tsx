"use client";

/**
 * The "Review" tab of the Knowledge base page (task T-610): approve or reject proof points.
 *
 * Needed so an admin can decide, once, which AI-proposed proof points become approved knowledge
 * items. It lists the candidates that survived the automatic filters (or, on request, the hidden
 * auto-rejected ones with their reason and a Rescue button), shows the source excerpt the server
 * returns with each (`source_text`, `source_location`), and offers single and bulk approve and
 * reject plus edit-then-approve. Every decision and rule is the server's; this screen only sends
 * the click and shows the answer. Admin only: the parent does not render it for reps.
 */
import { useState } from "react";

import styles from "./KnowledgeSources.module.css";

import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import Checkbox from "@/components/ui/Checkbox";
import Dialog from "@/components/ui/Dialog";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import { useToast } from "@/components/ui/Toast";
import {
  approveKnowledgeCandidateKnowledgeCandidatesCandidateIdApprovePost,
  bulkApproveKnowledgeCandidatesKnowledgeCandidatesBulkApprovePost,
  bulkRejectKnowledgeCandidatesKnowledgeCandidatesBulkRejectPost,
  describeActionFailure,
  describeBulkResult,
  listKnowledgeCandidatesKnowledgeCandidatesGet,
  listKnowledgeSourcesKnowledgeSourcesGet,
  rejectKnowledgeCandidateKnowledgeCandidatesCandidateIdRejectPost,
  rescueKnowledgeCandidateKnowledgeCandidatesCandidateIdRescuePost,
  REVIEW_PAGE_SIZE,
  type CandidateResponse,
} from "@/lib/content/knowledgeSources";
import { useLoad, type LoadResult } from "@/lib/content/useLoad";

const HELPER_TEXT =
  "Approve a proof point once; it is then available to the email writer. Rejected ones will not come back.";

/** The small dialog of "Edit then approve". */
function EditApproveDialog({
  candidate,
  busy,
  error,
  onSave,
  onClose,
}: Readonly<{
  candidate: CandidateResponse;
  busy: boolean;
  error: string | null;
  onSave: (text: string) => void;
  onClose: () => void;
}>) {
  const [text, setText] = useState(candidate.text);
  return (
    <Dialog
      title="Edit then approve"
      description="Change the wording if needed. Only facts that appear in the source should stay."
      size="form"
      onClose={onClose}
      closeLabel="Close"
      dismissOnBackdrop={false}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} disabled={text.trim() === ""} onClick={() => onSave(text)}>
            Approve with this text
          </Button>
        </>
      }
    >
      <label className="field">
        <span>Proof point</span>
        <textarea
          className={styles.textArea}
          value={text}
          maxLength={600}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </Dialog>
  );
}

/** Renders the filters, the candidate list and the bulk actions. */
export default function KnowledgeReviewPanel({
  refreshKey,
  onChanged,
  onItemsChanged,
}: Readonly<{
  /** A change reloads the list (a new source finished, for example). */
  refreshKey: number;
  /** Called after any decision so the waiting count refreshes. */
  onChanged: () => void;
  /** Called after an approval so the Items tab shows the new item. */
  onItemsChanged: () => void;
}>) {
  const notify = useToast();
  const [showHidden, setShowHidden] = useState(false);
  const [sourceId, setSourceId] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [editing, setEditing] = useState<CandidateResponse | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);

  const sources = useLoad(() => listKnowledgeSourcesKnowledgeSourcesGet(), `s${refreshKey}`);
  const { data, error, loading, reload } = useLoad(
    () =>
      listKnowledgeCandidatesKnowledgeCandidatesGet({
        query: {
          verdict: showHidden ? "auto_rejected" : "pending",
          source_id: sourceId || undefined,
          limit: REVIEW_PAGE_SIZE,
          offset: (page - 1) * REVIEW_PAGE_SIZE,
        },
      }),
    `${showHidden}|${sourceId}|${page}|${refreshKey}|${round}`,
  );
  const candidates = data?.items ?? [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / REVIEW_PAGE_SIZE));
  const visibleIds = candidates.map((candidate) => candidate.id);
  const chosen = visibleIds.filter((id) => selected.has(id));
  const allChosen = visibleIds.length > 0 && chosen.length === visibleIds.length;

  /** Reloads the list and tells the page something changed (count badge, Items tab). */
  function refresh(approved: boolean) {
    setSelected(new Set());
    setRound((count) => count + 1); // a new key makes the list load again
    onChanged();
    if (approved) onItemsChanged();
  }

  function toggle(set: ReadonlySet<string>, id: string): Set<string> {
    const next = new Set(set);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  }

  /** Runs one decision call; shows a toast and refreshes. Returns true on success. */
  async function decide(
    call: Promise<LoadResult<CandidateResponse>>,
    success: string,
    approved: boolean,
  ): Promise<boolean> {
    setBusy(true);
    const result = await call;
    setBusy(false);
    if (!result.data) {
      notify(describeActionFailure(result.response?.status, result.error), "error");
      // The candidate may have been decided or removed meanwhile: show the server's list.
      if (result.response?.status === 404 || result.response?.status === 409) refresh(false);
      return false;
    }
    notify(success);
    refresh(approved);
    return true;
  }

  async function bulk(kind: "approve" | "reject") {
    setBusy(true);
    const body = { ids: chosen };
    const result =
      kind === "approve"
        ? await bulkApproveKnowledgeCandidatesKnowledgeCandidatesBulkApprovePost({ body })
        : await bulkRejectKnowledgeCandidatesKnowledgeCandidatesBulkRejectPost({ body });
    setBusy(false);
    if (!result.data) {
      notify(describeActionFailure(result.response?.status, result.error), "error");
      return;
    }
    notify(describeBulkResult(kind === "approve" ? "approved" : "rejected", result.data));
    refresh(kind === "approve" && result.data.succeeded > 0);
  }

  async function saveEdit(candidate: CandidateResponse, text: string) {
    setEditError(null);
    setBusy(true);
    const result = await approveKnowledgeCandidateKnowledgeCandidatesCandidateIdApprovePost({
      path: { candidate_id: candidate.id },
      body: { text },
    });
    setBusy(false);
    if (!result.data) {
      setEditError(describeActionFailure(result.response?.status, result.error));
      return;
    }
    setEditing(null);
    notify("Approved with your changes. It will appear under Items once embedded.");
    refresh(true);
  }

  return (
    <div>
      <p className={`muted ${styles.helper}`}>{HELPER_TEXT}</p>

      <div className={styles.reviewToolbar}>
        <Select
          label="Source"
          value={sourceId}
          onChange={(event) => {
            setSourceId(event.target.value);
            setPage(1);
            setSelected(new Set());
          }}
        >
          <option value="">All sources</option>
          {(sources.data?.items ?? []).map((source) => (
            <option key={source.id} value={source.id}>
              {source.name}
            </option>
          ))}
        </Select>
        <Checkbox
          checked={showHidden}
          onChange={(event) => {
            setShowHidden(event.target.checked);
            setPage(1);
            setSelected(new Set());
          }}
        >
          Show auto-rejected
        </Checkbox>
        {!showHidden && candidates.length > 0 && (
          <>
            <Checkbox
              checked={allChosen}
              onChange={(event) => setSelected(event.target.checked ? new Set(visibleIds) : new Set())}
            >
              Select all on this page
            </Checkbox>
            <Button variant="primary" disabled={busy || chosen.length === 0} onClick={() => void bulk("approve")}>
              Approve selected
            </Button>
            <Button variant="secondary" disabled={busy || chosen.length === 0} onClick={() => void bulk("reject")}>
              Reject selected
            </Button>
          </>
        )}
      </div>

      {loading && <Skeleton label="Loading proof points…" lines={5} />}
      {!loading && error && <ErrorState message={error} onRetry={reload} />}
      {!loading && !error && candidates.length === 0 && (
        <EmptyState
          title={showHidden ? "No auto-rejected proof points." : "No proof points waiting."}
          description={showHidden ? undefined : "Upload a document to get started."}
        />
      )}
      {!loading && !error && candidates.length > 0 && (
        <ul className={styles.reviewList} aria-label={showHidden ? "Auto-rejected proof points" : "Proof points to review"}>
          {candidates.map((candidate) => {
            const isOpen = expanded.has(candidate.id);
            return (
              <li className={styles.reviewRow} key={candidate.id}>
                {!showHidden && (
                  <input
                    type="checkbox"
                    aria-label={`Select: ${candidate.text}`}
                    checked={selected.has(candidate.id)}
                    onChange={() => setSelected(toggle(selected, candidate.id))}
                  />
                )}
                <div className={styles.reviewBody}>
                  <p className={styles.proofText}>{candidate.text}</p>
                  <p className={`muted ${styles.meta}`}>
                    {candidate.source_name}
                    {candidate.source_location ? ` · ${candidate.source_location}` : ""}{" "}
                    {showHidden && candidate.auto_reason_label && (
                      <Badge tone="warning">{candidate.auto_reason_label}</Badge>
                    )}
                  </p>
                  <button
                    className="link-button"
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setExpanded(toggle(expanded, candidate.id))}
                  >
                    {isOpen ? "▾ Hide source excerpt" : "▸ Show source excerpt"}
                  </button>
                  {isOpen && (
                    <blockquote className={styles.excerpt} aria-label="Source excerpt">
                      {candidate.source_text}
                    </blockquote>
                  )}
                </div>
                <div className={styles.rowActions}>
                  {showHidden ? (
                    <Button
                      size="sm"
                      disabled={busy}
                      aria-label={`Rescue: ${candidate.text}`}
                      onClick={() =>
                        void decide(
                          rescueKnowledgeCandidateKnowledgeCandidatesCandidateIdRescuePost({
                            path: { candidate_id: candidate.id },
                          }),
                          "Rescued. It is now waiting under Review.",
                          false,
                        )
                      }
                    >
                      Rescue
                    </Button>
                  ) : (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={busy}
                        aria-label={`Approve: ${candidate.text}`}
                        onClick={() =>
                          void decide(
                            approveKnowledgeCandidateKnowledgeCandidatesCandidateIdApprovePost({
                              path: { candidate_id: candidate.id },
                              body: {},
                            }),
                            "Approved. It will appear under Items once embedded.",
                            true,
                          )
                        }
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        disabled={busy}
                        aria-label={`Edit then approve: ${candidate.text}`}
                        onClick={() => {
                          setEditError(null);
                          setEditing(candidate);
                        }}
                      >
                        Edit then approve
                      </Button>
                      <Button
                        size="sm"
                        disabled={busy}
                        aria-label={`Reject: ${candidate.text}`}
                        onClick={() =>
                          void decide(
                            rejectKnowledgeCandidateKnowledgeCandidatesCandidateIdRejectPost({
                              path: { candidate_id: candidate.id },
                            }),
                            "Rejected. It will not come back.",
                            false,
                          )
                        }
                      >
                        Reject
                      </Button>
                    </>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {!loading && total > REVIEW_PAGE_SIZE && (
        <div className={styles.pager}>
          <Button size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <span aria-live="polite">
            Page {page} of {pageCount}
          </span>
          <Button size="sm" disabled={page >= pageCount} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}

      {editing && (
        <EditApproveDialog
          candidate={editing}
          busy={busy}
          error={editError}
          onSave={(text) => void saveEdit(editing, text)}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}

