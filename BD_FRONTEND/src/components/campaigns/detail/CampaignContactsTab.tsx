"use client";

/**
 * The Contacts tab of one campaign: the leads selected for it, with search, sort and paging.
 *
 * Needed because Contacts belong to ONE campaign (T-236), not to the campaigns list. It reads the
 * existing leads endpoint of the campaign and shows only what that endpoint returns (name, job
 * title, company and the lead's status in this campaign; the endpoint deliberately has no email,
 * industry or location). Search and sort work on the page already loaded; paging asks the server.
 * There is no "Add contact" button: no endpoint adds leads to an existing campaign.
 */
import { useEffect, useMemo, useState } from "react";

import DataTable, { type Column, type SortState } from "@/components/ui/DataTable";
import EmptyState from "@/components/ui/EmptyState";
import SearchField from "@/components/ui/SearchField";
import Skeleton from "@/components/ui/Skeleton";
import {
  listCampaignLeadsCampaignsCampaignIdLeadsGet,
  type CampaignLeadListResponse,
  type CampaignLeadResponse,
} from "@/lib/campaigns/api";
import {
  describeCampaignFailure,
  filterLeadsBySearch,
  leadProgressBadgeClass,
  leadProgressLabel,
} from "@/lib/campaigns/campaigns";

const PAGE_SIZE = 25;

/** Text a column sorts by (empty values last when ascending). */
function sortValue(lead: CampaignLeadResponse, key: string): string {
  if (key === "title") return lead.title ?? "";
  if (key === "company") return lead.company_name ?? "";
  if (key === "status") return leadProgressLabel(lead);
  return lead.name;
}

const COLUMNS: readonly Column<CampaignLeadResponse>[] = [
  { key: "name", header: "Name", sortable: true, cell: (lead) => lead.name },
  { key: "title", header: "Job title", sortable: true, cell: (lead) => lead.title ?? "—" },
  { key: "company", header: "Company", sortable: true, cell: (lead) => lead.company_name ?? "—" },
  {
    key: "status",
    header: "Status in this campaign",
    sortable: true,
    cell: (lead) => <span className={leadProgressBadgeClass(lead)}>{leadProgressLabel(lead)}</span>,
  },
];

/** Renders the campaign's leads table. */
export default function CampaignContactsTab({ campaignId }: Readonly<{ campaignId: string }>) {
  const [page, setPage] = useState(1);
  const [data, setData] = useState<CampaignLeadListResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortState>({ key: "name", direction: "asc" });

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await listCampaignLeadsCampaignsCampaignIdLeadsGet({
          path: { campaign_id: campaignId },
          query: { limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE },
        });
        if (cancelled) return;
        if (result.data) {
          setData(result.data);
          setError(null);
        } else {
          setError(describeCampaignFailure(result.response?.status, result.error));
        }
      } catch {
        if (!cancelled) setError(describeCampaignFailure(undefined));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [campaignId, page]);

  const rows = useMemo(() => {
    const found = filterLeadsBySearch(data?.items ?? [], search);
    const factor = sort.direction === "asc" ? 1 : -1;
    return found.sort(
      (a, b) =>
        factor * sortValue(a, sort.key).localeCompare(sortValue(b, sort.key), undefined, { sensitivity: "base" }),
    );
  }, [data, search, sort]);

  if (error && !data) {
    return (
      <p className="notice notice-error" role="alert">
        {error}
      </p>
    );
  }
  if (!data) return <Skeleton label="Loading…" lines={5} />;

  return (
    <section className="camp-detail-tab" aria-label="Campaign contacts">
      <div className="camp-detail-toolbar">
        <div className="camp-search">
          <SearchField
            label="Search contacts"
            hideLabel
            placeholder="Search name, title or company"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
      </div>
      <div className="card ui-table-card camp-card">
        <DataTable
          caption="Leads in this campaign"
          columns={COLUMNS}
          rows={rows}
          rowId={(lead) => lead.person_id}
          rowHref={(lead) => `/leads/${lead.person_id}`}
          sort={sort}
          onSortChange={(key) =>
            setSort((current) => ({
              key,
              direction: current.key === key && current.direction === "asc" ? "desc" : "asc",
            }))
          }
          noun={["contact", "contacts"]}
          pagination={{ page, pageSize: PAGE_SIZE, total: data.total, onPageChange: setPage, variant: "numbered" }}
          empty={
            <EmptyState
              title={search.trim() ? "No contacts match." : "No contacts in this campaign yet."}
              description={search.trim() ? "Change the search to see more." : undefined}
            />
          }
        />
      </div>
    </section>
  );
}
