"use client";

/**
 * The Opt-outs screen: search, add and remove (task M3-B1, D-066, D-067).
 *
 * Needed so any BD user can see which addresses must never be contacted, add one, and so a
 * admin can remove one with a reason. The screen only calls the generated client and
 * shows the server's answer: every button is shown to every signed-in user, the server allows
 * or refuses (a refusal appears as a message), and the server normalizes the address and
 * requires the reason. A removal needs a second click.
 */
import { useEffect, useState, type FormEvent } from "react";

import {
  addOptOutOptOutsPost,
  listOptOutsOptOutsGet,
  removeOptOutOptOutsOptOutIdRemovePost,
  type OptOutListResponse,
  type OptOutResponse,
  type OptOutSource,
  type OptOutStatus,
} from "@/lib/api-client";
import { formatDate, SOURCE_LABELS, sourceLabel, STATUS_OPTIONS } from "@/lib/optouts/optouts";
import PageBreadcrumb from "@/components/ui/PageBreadcrumb";
import { describeReviewFailure } from "@/lib/quality/review";

const PAGE_SIZE = 25;

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;
type Loaded = Readonly<{ key: string; data: OptOutListResponse | null; error: string | null }>;
type Filters = {
  search: string;
  reason: string;
  source: OptOutSource | "";
  status: OptOutStatus;
  createdFrom: string;
  createdTo: string;
};

const EMPTY_FILTERS: Filters = {
  search: "",
  reason: "",
  source: "",
  status: "active",
  createdFrom: "",
  createdTo: "",
};

/** Renders the filters, the add form, the table of opt-outs and the remove step. */
export default function OptOutsScreen() {
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS);
  const [offset, setOffset] = useState(0);
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [newEmail, setNewEmail] = useState("");
  const [newReason, setNewReason] = useState("");
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [removeReason, setRemoveReason] = useState("");
  const [busy, setBusy] = useState(false);

  const requestKey = `${JSON.stringify(applied)}|${offset}|${reloadCount}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await listOptOutsOptOutsGet({
        query: {
          search: applied.search || undefined,
          reason: applied.reason || undefined,
          source: applied.source || undefined,
          status: applied.status,
          created_from: applied.createdFrom || undefined,
          created_to: applied.createdTo || undefined,
          limit: PAGE_SIZE,
          offset,
        },
      });
      if (cancelled) return;
      setLoaded({
        key: requestKey,
        data: result.data ?? null,
        error: result.data ? null : describeReviewFailure(result.response?.status, result.error),
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [applied, offset, requestKey]);

  const rows = loaded?.data?.items ?? [];
  const total = loaded?.data?.total ?? 0;

  function applyFilters(event: FormEvent) {
    event.preventDefault();
    setApplied({ ...draft, search: draft.search.trim(), reason: draft.reason.trim() });
    setOffset(0);
  }

  async function handleAdd(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
    const result = await addOptOutOptOutsPost({
      body: { email: newEmail, reason: newReason.trim() === "" ? null : newReason },
    });
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeReviewFailure(result.response?.status, result.error) });
      return;
    }
    setNewEmail("");
    setNewReason("");
    setNotice({ kind: "success", text: "Opt-out added." });
    setReloadCount((count) => count + 1);
  }

  function startRemove(row: OptOutResponse) {
    setRemovingId(row.id);
    setRemoveReason("");
    setNotice(null);
  }

  async function confirmRemove(row: OptOutResponse) {
    setBusy(true);
    setNotice(null);
    const result = await removeOptOutOptOutsOptOutIdRemovePost({
      path: { opt_out_id: row.id },
      body: { reason: removeReason },
    });
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeReviewFailure(result.response?.status, result.error) });
      // The row is gone or already removed: refresh so the list shows the truth.
      if (result.response?.status === 404 || result.response?.status === 409) {
        setRemovingId(null);
        setReloadCount((count) => count + 1);
      }
      return;
    }
    setRemovingId(null);
    setNotice({ kind: "success", text: "Opt-out removed. The address is kept on record." });
    setReloadCount((count) => count + 1);
  }

  return (
    <div className="fit-page">
      <PageBreadcrumb items={[{ label: "Leads", href: "/leads" }, { label: "Opt-outs" }]} />
      <p>
        Addresses on this list are never contacted. Anyone can add one; removing one needs a
        reason and is allowed for admins only. A removed opt-out stays on record.
      </p>

      <form className="toolbar" onSubmit={(e) => void handleAdd(e)} aria-label="Add opt-out">
        <label className="field">
          <span>Email address</span>
          <input type="text" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} />
        </label>
        <label className="field">
          <span>Reason (optional)</span>
          <input type="text" value={newReason} onChange={(e) => setNewReason(e.target.value)} />
        </label>
        <button className="button" type="submit" disabled={busy}>
          Add opt-out
        </button>
      </form>

      <form className="toolbar" onSubmit={applyFilters} aria-label="Filter opt-outs">
        <label className="field">
          <span>Address contains</span>
          <input
            type="text"
            value={draft.search}
            onChange={(e) => setDraft({ ...draft, search: e.target.value })}
          />
        </label>
        <label className="field">
          <span>Reason contains</span>
          <input
            type="text"
            value={draft.reason}
            onChange={(e) => setDraft({ ...draft, reason: e.target.value })}
          />
        </label>
        <label className="field">
          <span>Source</span>
          <select
            value={draft.source}
            onChange={(e) => setDraft({ ...draft, source: e.target.value as OptOutSource | "" })}
          >
            <option value="">Any source</option>
            {Object.entries(SOURCE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Status</span>
          <select
            value={draft.status}
            onChange={(e) => setDraft({ ...draft, status: e.target.value as OptOutStatus })}
          >
            {STATUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Added from</span>
          <input
            type="date"
            value={draft.createdFrom}
            onChange={(e) => setDraft({ ...draft, createdFrom: e.target.value })}
          />
        </label>
        <label className="field">
          <span>Added to</span>
          <input
            type="date"
            value={draft.createdTo}
            onChange={(e) => setDraft({ ...draft, createdTo: e.target.value })}
          />
        </label>
        <button className="button button-secondary" type="submit">
          Search
        </button>
      </form>

      {notice && (
        <p className={`notice notice-${notice.kind}`} role={notice.kind === "error" ? "alert" : "status"}>
          {notice.text}
        </p>
      )}
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && loaded?.data && rows.length === 0 && <p>No opt-outs match this filter.</p>}

      {rows.length > 0 && (
        <div className="fit-scroll">
        <table className="data-table">
          <caption className="visually-hidden">Opt-outs</caption>
          <thead>
            <tr>
              <th scope="col">Address</th>
              <th scope="col">Source</th>
              <th scope="col">Reason</th>
              <th scope="col">Added</th>
              <th scope="col">Status</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>{row.email}</td>
                <td>{sourceLabel(row.source)}</td>
                <td>{row.reason ?? "—"}</td>
                <td>{formatDate(row.created_at)}</td>
                <td>
                  {row.is_active
                    ? "Active"
                    : `Removed ${formatDate(row.removed_at)}: ${row.removal_reason ?? "—"}`}
                </td>
                <td>
                  {row.is_active && removingId !== row.id && (
                    <button
                      className="button button-secondary"
                      type="button"
                      aria-label={`Remove ${row.email}`}
                      onClick={() => startRemove(row)}
                    >
                      Remove
                    </button>
                  )}
                  {row.is_active && removingId === row.id && (
                    <div className="row-actions">
                      <input
                        type="text"
                        aria-label={`Reason for removing ${row.email}`}
                        value={removeReason}
                        onChange={(e) => setRemoveReason(e.target.value)}
                      />
                      <button
                        className="button"
                        type="button"
                        disabled={busy}
                        onClick={() => void confirmRemove(row)}
                      >
                        Confirm remove
                      </button>
                      <button
                        className="button button-secondary"
                        type="button"
                        onClick={() => setRemovingId(null)}
                      >
                        Keep opted out
                      </button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}

      {total > 0 && (
        <nav className="pager" aria-label="Opt-out pages">
          <span>
            Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
          </span>
          <button
            className="button button-secondary"
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            className="button button-secondary"
            type="button"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next
          </button>
        </nav>
      )}
    </div>
  );
}
