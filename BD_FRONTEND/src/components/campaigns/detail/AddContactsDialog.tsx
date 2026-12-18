"use client";

/**
 * The "Add contacts" dialog, opened from the campaign header and the Contacts tab (T-467, T-203).
 *
 * Needed so the owner can add more leads to a campaign until it is fully approved: it searches the
 * existing lead search, marks leads that are already in the campaign or ineligible (by what the
 * search returns), and sends the ticked ids to POST /campaigns/{id}/leads. It does not pre-filter
 * what the server would say: the server decides, and its skipped reasons are shown afterwards. A
 * refusal (stage not allowed, fully approved, not permitted) is shown inside the dialog, which
 * stays open. Past the draft stage a short line says the new contacts are drafted right away.
 */
import { useCallback, useEffect, useState } from "react";

import Button from "@/components/ui/Button";
import Checkbox from "@/components/ui/Checkbox";
import DataTable, { type Column } from "@/components/ui/DataTable";
import Dialog from "@/components/ui/Dialog";
import EmptyState from "@/components/ui/EmptyState";
import SearchField from "@/components/ui/SearchField";
import Skeleton from "@/components/ui/Skeleton";
import { useToast } from "@/components/ui/Toast";
import {
  addCampaignLeadsCampaignsCampaignIdLeadsPost,
  type SearchRow,
} from "@/lib/campaigns/api";
import {
  addedMessage,
  ADD_DIALOG_PAGE_SIZE,
  candidateState,
  loadMemberIds,
  searchCandidates,
} from "@/lib/campaigns/add-leads";
import { describeCampaignFailure } from "@/lib/campaigns/campaigns";
import { displayName } from "@/lib/search/format";

/** Shown at the top of the dialog once the campaign is past the draft stage (T-203). */
export const DRAFTED_RIGHT_AWAY_NOTE =
  "New contacts are drafted right away. The campaign shows Generating for a moment and approvals pause until their drafts are ready.";

/**
 * Renders the dialog; mount it only while it is open. `onAdded` runs after a successful save.
 * `draftedRightAway` is true for a campaign that is not a draft (the new leads are drafted at once).
 */
export default function AddContactsDialog({
  campaignId,
  onClose,
  onAdded,
  draftedRightAway = false,
}: Readonly<{
  campaignId: string;
  onClose: () => void;
  onAdded: () => void;
  draftedRightAway?: boolean;
}>) {
  const toast = useToast();
  const [text, setText] = useState("");
  const [rows, setRows] = useState<SearchRow[]>([]);
  const [total, setTotal] = useState(0);
  // Pages of results loaded so far (each query pages by this, not by the merged row count).
  const [pages, setPages] = useState(1);
  const [memberIds, setMemberIds] = useState<ReadonlySet<string>>(new Set());
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // The campaign's current contacts, read once when the dialog opens.
  useEffect(() => {
    let cancelled = false;
    loadMemberIds(campaignId)
      .then((ids) => {
        if (!cancelled) setMemberIds(ids);
      })
      .catch(() => {
        if (!cancelled) setLoadError(describeCampaignFailure(undefined));
      });
    return () => {
      cancelled = true;
    };
  }, [campaignId]);

  // The first page for the typed text, a moment after typing stops.
  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setLoading(true);
      searchCandidates(text, 0)
        .then((page) => {
          if (cancelled) return;
          setRows(page.rows);
          setTotal(page.total);
          setPages(1);
          setLoadError(null);
        })
        .catch(() => {
          if (!cancelled) setLoadError(describeCampaignFailure(undefined));
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [text]);

  const loadMore = useCallback(async () => {
    setLoading(true);
    try {
      const page = await searchCandidates(text, pages * ADD_DIALOG_PAGE_SIZE);
      setPages((current) => current + 1);
      setRows((current) => {
        const known = new Set(current.map((row) => row.person_id));
        return [...current, ...page.rows.filter((row) => !known.has(row.person_id))];
      });
      setTotal(page.total);
    } catch {
      setLoadError(describeCampaignFailure(undefined));
    } finally {
      setLoading(false);
    }
  }, [text, pages]);

  function toggle(personId: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(personId);
      else next.delete(personId);
      return next;
    });
  }

  async function save() {
    setSaving(true);
    setSaveError(null);
    try {
      const result = await addCampaignLeadsCampaignsCampaignIdLeadsPost({
        path: { campaign_id: campaignId },
        body: { person_ids: Array.from(selected) },
      });
      if (result.data) {
        toast(addedMessage(result.data), "success");
        onAdded();
        onClose();
      } else {
        // The server's own message (for example "All leads are already approved, so contacts can
        // no longer be added."), never the raw error object.
        setSaveError(describeCampaignFailure(result.response?.status, result.error));
      }
    } catch {
      setSaveError(describeCampaignFailure(undefined));
    } finally {
      setSaving(false);
    }
  }

  const columns: readonly Column<SearchRow>[] = [
    {
      key: "select",
      header: "Select",
      cell: (row) => {
        const state = candidateState(row, memberIds);
        return (
          <Checkbox
            checked={selected.has(row.person_id)}
            disabled={state.blocked}
            onChange={(event) => toggle(row.person_id, event.target.checked)}
          >
            <span className="visually-hidden">Select {displayName(row)}</span>
          </Checkbox>
        );
      },
    },
    { key: "name", header: "Name", cell: (row) => displayName(row) },
    { key: "title", header: "Job title", cell: (row) => row.title ?? "—" },
    { key: "company", header: "Company", cell: (row) => row.company?.name ?? "—" },
    { key: "email", header: "Email", cell: (row) => row.primary_email?.address ?? "—" },
    { key: "status", header: "Status", cell: (row) => candidateState(row, memberIds).note },
  ];

  const count = selected.size;
  return (
    <Dialog
      title="Add contacts"
      size="list"
      closeLabel="Close"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={count === 0 || saving} onClick={() => void save()}>
            {saving ? "Adding…" : `Add ${count} ${count === 1 ? "contact" : "contacts"}`}
          </Button>
        </>
      }
    >
      <div className="add-contacts">
        {draftedRightAway && <p className="notice notice-info">{DRAFTED_RIGHT_AWAY_NOTE}</p>}
        <SearchField
          label="Search leads"
          placeholder="Search by job title or company"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        {saveError && (
          <p className="notice notice-error" role="alert">
            {saveError}
          </p>
        )}
        {loadError && (
          <p className="notice notice-error" role="alert">
            {loadError}
          </p>
        )}
        {loading && rows.length === 0 ? (
          <Skeleton label="Loading…" lines={4} />
        ) : (
          <DataTable
            caption="Leads that can be added"
            columns={columns}
            rows={rows}
            rowId={(row) => row.person_id}
            noun={["lead", "leads"]}
            hideCount
            empty={<EmptyState title="No leads match." description="Change the search to see more." />}
          />
        )}
        {pages * ADD_DIALOG_PAGE_SIZE < total && (
          <Button onClick={() => void loadMore()} disabled={loading}>
            Load more
          </Button>
        )}
      </div>
    </Dialog>
  );
}
