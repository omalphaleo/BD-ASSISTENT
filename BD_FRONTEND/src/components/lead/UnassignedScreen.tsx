"use client";

/**
 * The Unassigned leads screen: list, select and assign an owner (task M3-B3, D-075).
 *
 * Needed so a manager or admin can hand out leads that imports left without an owner. Works from
 * its own list, not from the search selection. The screen only calls the generated client and
 * shows the server's answer: it is shown to every signed-in user and the server allows or refuses
 * (a refusal appears as a message); the server also checks that the owner is an active user and
 * that every lead exists (all or nothing). Assigning needs a second click.
 */
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import {
  assignOwnerInBulkPeopleOwnerPost,
  getAssignableUsersImportsAssignableUsersGet,
  listUnassignedPeopleUnassignedGet,
  type AssignableUserResponse,
  type UnassignedListResponse,
} from "@/lib/api-client";
import { assignedNotice, leadName } from "@/lib/lead/assignment";
import { describeReviewFailure } from "@/lib/quality/review";

const PAGE_SIZE = 25;

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;
type Loaded = Readonly<{ key: string; data: UnassignedListResponse | null; error: string | null }>;

/** Renders the search box, the selectable table, the owner picker and the confirm step. */
export default function UnassignedScreen() {
  const [search, setSearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [owners, setOwners] = useState<AssignableUserResponse[]>([]);
  const [ownerId, setOwnerId] = useState("");
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);

  const requestKey = `${appliedSearch}|${offset}|${reloadCount}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await listUnassignedPeopleUnassignedGet({
        query: { search: appliedSearch || undefined, limit: PAGE_SIZE, offset },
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
  }, [appliedSearch, offset, requestKey]);

  useEffect(() => {
    let cancelled = false;
    async function loadOwners() {
      const result = await getAssignableUsersImportsAssignableUsersGet();
      if (!cancelled && result.data) setOwners(result.data);
    }
    void loadOwners();
    return () => {
      cancelled = true;
    };
  }, []);

  const rows = loaded?.data?.items ?? [];
  const total = loaded?.data?.total ?? 0;
  const owner = owners.find((candidate) => candidate.id === ownerId);

  function applySearch(event: FormEvent) {
    event.preventDefault();
    setAppliedSearch(search.trim());
    setOffset(0);
    setSelected(new Set());
    setConfirming(false);
  }

  function toggle(id: string, checked: boolean) {
    const next = new Set(selected);
    if (checked) next.add(id);
    else next.delete(id);
    setSelected(next);
    setConfirming(false);
  }

  function toggleAllOnPage(checked: boolean) {
    setSelected(checked ? new Set(rows.map((row) => row.id)) : new Set());
    setConfirming(false);
  }

  async function confirmAssign() {
    setBusy(true);
    setNotice(null);
    const result = await assignOwnerInBulkPeopleOwnerPost({
      body: { person_ids: [...selected], owner_id: ownerId },
    });
    setBusy(false);
    setConfirming(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeReviewFailure(result.response?.status, result.error) });
      // A lead is gone: show the truth again so the selection can be rebuilt.
      if (result.response?.status === 404) {
        setSelected(new Set());
        setReloadCount((count) => count + 1);
      }
      return;
    }
    setNotice({ kind: "success", text: assignedNotice(result.data.assigned, result.data.unchanged) });
    setSelected(new Set());
    setReloadCount((count) => count + 1);
  }

  const allOnPageSelected = rows.length > 0 && rows.every((row) => selected.has(row.id));

  return (
    <div className="fit-page">
      <h1>Unassigned leads</h1>
      <p>
        These leads have no owner yet. Tick the leads, choose who should own them and assign. An
        owner is for assignment and notifications; everyone can still see every lead.
      </p>

      <form className="toolbar" onSubmit={applySearch} aria-label="Search unassigned leads">
        <label className="field">
          <span>Search name, title or company</span>
          <input type="text" value={search} onChange={(e) => setSearch(e.target.value)} />
        </label>
        <button className="button button-secondary" type="submit">
          Search
        </button>
      </form>

      <div className="toolbar">
        <label className="field">
          <span>Assign to</span>
          <select
            value={ownerId}
            onChange={(e) => {
              setOwnerId(e.target.value);
              setConfirming(false);
            }}
          >
            <option value="">Choose a user…</option>
            {owners.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {candidate.email}
              </option>
            ))}
          </select>
        </label>
        {!confirming && (
          <button
            className="button"
            type="button"
            disabled={busy || selected.size === 0 || ownerId === ""}
            onClick={() => setConfirming(true)}
          >
            Assign selected
          </button>
        )}
        {confirming && (
          <div className="row-actions">
            <span>
              Assign {selected.size} lead{selected.size === 1 ? "" : "s"} to {owner?.email}?
            </span>
            <button className="button" type="button" disabled={busy} onClick={() => void confirmAssign()}>
              Confirm assign
            </button>
            <button className="button button-secondary" type="button" onClick={() => setConfirming(false)}>
              Keep editing
            </button>
          </div>
        )}
      </div>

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
      {!loading && loaded?.data && rows.length === 0 && <p>No unassigned leads match.</p>}

      {rows.length > 0 && (
        <div className="fit-scroll">
        <table className="data-table">
          <caption className="visually-hidden">Unassigned leads</caption>
          <thead>
            <tr>
              <th scope="col">
                <input
                  type="checkbox"
                  aria-label="Select all leads on this page"
                  checked={allOnPageSelected}
                  onChange={(e) => toggleAllOnPage(e.target.checked)}
                />
              </th>
              <th scope="col">Lead</th>
              <th scope="col">Job title</th>
              <th scope="col">Company</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Select ${leadName(row)}`}
                    checked={selected.has(row.id)}
                    onChange={(e) => toggle(row.id, e.target.checked)}
                  />
                </td>
                <td>
                  <Link href={`/leads/${row.id}`}>{leadName(row)}</Link>
                </td>
                <td>{row.title ?? "—"}</td>
                <td>{row.company_name ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}

      {total > 0 && (
        <nav className="pager" aria-label="Unassigned lead pages">
          <span>
            Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
          </span>
          <button
            className="button button-secondary"
            type="button"
            disabled={offset === 0}
            onClick={() => {
              setOffset(Math.max(0, offset - PAGE_SIZE));
              setSelected(new Set());
            }}
          >
            Previous
          </button>
          <button
            className="button button-secondary"
            type="button"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => {
              setOffset(offset + PAGE_SIZE);
              setSelected(new Set());
            }}
          >
            Next
          </button>
        </nav>
      )}
    </div>
  );
}
