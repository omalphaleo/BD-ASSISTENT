"use client";

/**
 * The campaign list: every campaign the signed-in user may see (task M4-B2).
 *
 * T-261: the header is the shared PageHeader (title, the same description, New campaign on the
 * right), loading shows a skeleton, an empty list and a failed load offer a next step, and the
 * table header uses the shared navy band. The table sits inside an elevated card with
 * color-coded status pills. For an admin
 * the list reloads every 20 seconds and when the tab gets focus, and a campaign with a lead waiting
 * for approval shows the "Waiting for approval" status on an amber row, the same colour as the badge (T-224, T-205). Presentation only:
 * the server's campaign status decides.
 *
 * T-217 (Apollo-style layout): wide page; T-236: the Contacts / Emails / Activity tabs moved into
 * the campaign detail page (they belong to one campaign), so this page has no tab row; the search
 * sits at the far right of the status strip's row; a status strip with counts (campaign lifecycle statuses that exist in the list, "All campaigns"
 * first, no contact-engagement states because campaigns do not have them); search over name,
 * owner and mailbox, and for an admin an owner filter. Filtering is done in the browser on the
 * list the server already returned, so no request, permission or approval rule changes.
 *
 * T-536 (layout restyle): the New campaign button has a plus icon, the search row also has a
 * "Sort by" choice (Recent, Oldest, Name, Most leads, Target date; all from fields the list
 * already has), each row has a small Edit/View/Review button and a "..." menu of links to existing
 * pages, the status badge has an icon, and the table is paged (18 campaigns) with the shared
 * numbered pager. "Clicked" is not shown: the list response has no such number.
 */
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import CampaignRowMenu from "@/components/campaigns/CampaignRowMenu";
import ReviewIcon from "@/components/review/ReviewIcons";
import NumberedPager from "@/components/ui/NumberedPager";
import Button from "@/components/ui/Button";
import ButtonLink from "@/components/ui/ButtonLink";
import EmptyState from "@/components/ui/EmptyState";
import PageHeader from "@/components/ui/PageHeader";
import SearchField from "@/components/ui/SearchField";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import Tabs from "@/components/ui/Tabs";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";
import { useCurrentUser } from "@/lib/auth-context";
import { listCampaignsCampaignsGet, type CampaignListResponse } from "@/lib/campaigns/api";
import {
  CAMPAIGN_LIST_PAGE_SIZE,
  CAMPAIGN_SORTS,
  campaignStatusIcon,
  pageOfCampaigns,
  rowActionFor,
  rowMenuItems,
  sortCampaigns,
  type CampaignSort,
} from "@/lib/campaigns/campaign-list";
import {
  ADMIN_LIST_REFRESH_MS,
  campaignStatusBadgeClass,
  describeCampaignFailure,
  formatDate,
  STATUS_LABELS,
  statusLabel,
} from "@/lib/campaigns/campaigns";

type Loaded = Readonly<{ data: CampaignListResponse | null; error: string | null }>;

/** Renders the campaigns table with a link to each campaign and to the creation wizard. */
export default function CampaignList() {
  const currentUser = useCurrentUser();
  const role = currentUser.role;
  const isRep = role === "rep";
  const isAdmin = role === "admin";
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [reloadCount, setReloadCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await listCampaignsCampaignsGet();
        if (cancelled) return;
        setLoaded({
          data: result.data ?? null,
          error: result.data ? null : describeCampaignFailure(result.response?.status, result.error),
        });
      } catch {
        if (!cancelled) setLoaded({ data: null, error: describeCampaignFailure(undefined) });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [reloadCount]);

  // The admin sees a rep's request without reloading: every 20 seconds and on tab focus.
  useEffect(() => {
    if (!isAdmin) return;
    const bump = () => setReloadCount((count) => count + 1);
    const timer = setInterval(bump, ADMIN_LIST_REFRESH_MS);
    window.addEventListener("focus", bump);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", bump);
    };
  }, [isAdmin]);

  const [statusFilter, setStatusFilter] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [ownerFilter, setOwnerFilter] = useState("");
  const [sort, setSort] = useState<CampaignSort>("recent");
  const [page, setPage] = useState(1);

  const allRows = useMemo(() => loaded?.data?.items ?? [], [loaded]);
  const owners = useMemo(() => [...new Set(allRows.map((c) => c.owner.email))].sort(), [allRows]);
  // Search and owner narrow the list first; the status counts then describe what is left.
  const searched = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return allRows.filter(
      (campaign) =>
        (!ownerFilter || campaign.owner.email === ownerFilter) &&
        (!needle ||
          [campaign.name, campaign.owner.email, campaign.mailbox_email ?? ""].some((text) =>
            text.toLowerCase().includes(needle),
          )),
    );
  }, [allRows, search, ownerFilter]);
  const statusCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const campaign of searched) counts.set(campaign.status, (counts.get(campaign.status) ?? 0) + 1);
    return counts;
  }, [searched]);
  // Only statuses that occur in the list get a chip, in lifecycle order; unknown values go last.
  const statusChips = useMemo(() => {
    const present = new Set(allRows.map((campaign) => campaign.status));
    const known = Object.keys(STATUS_LABELS).filter((status) => present.has(status as never));
    return [...known, ...[...present].filter((status) => !(status in STATUS_LABELS))];
  }, [allRows]);
  const filtered = statusFilter ? searched.filter((campaign) => campaign.status === statusFilter) : searched;
  const rows = useMemo(() => sortCampaigns(filtered, sort), [filtered, sort]);
  const pageCount = Math.max(1, Math.ceil(rows.length / CAMPAIGN_LIST_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const shown = pageOfCampaigns(rows, currentPage, CAMPAIGN_LIST_PAGE_SIZE);
  const filtering = Boolean(statusFilter || search.trim() || ownerFilter);
  function clearFilters() {
    setStatusFilter(null);
    setSearch("");
    setOwnerFilter("");
    setPage(1);
  }

  return (
    <section className="ui-page camp-page">
      <PageHeader
        title="Campaigns"
        description="A campaign sends a three-email sequence to the eligible leads of a saved segment. Drafts are written for you to review before anything is sent."
        actions={
          isRep && (
            <ButtonLink variant="primary" href="/campaigns/new" className="camp-new-button">
              <ReviewIcon kind="plus" size={16} />
              New campaign
            </ButtonLink>
          )
        }
      />

      {loaded === null && <Skeleton label="Loading…" lines={5} />}
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}{" "}
          <Button size="sm" onClick={() => setReloadCount((count) => count + 1)}>
            Retry
          </Button>
        </p>
      )}
      {loaded?.data && rows.length === 0 && (
        <div className="card ui-empty-card">
          <EmptyState
            title="No campaigns yet."
            description={
              isRep
                ? "Use New campaign above to pick a saved segment and start drafting a sequence."
                : "Campaigns created by reps will show up here."
            }
          />
        </div>
      )}

      {allRows.length > 0 && (
        <div className="camp-toolbar">
          {/* T-252: the status filter is the shared Tabs look (separate buttons, count pill after the label). */}
          <Tabs
            variant="pressed"
            flush
            label="Filter by campaign status"
            activeId={statusFilter ?? "all"}
            tabs={[
              { id: "all", label: "All campaigns", badge: searched.length },
              ...statusChips.map((status) => ({
                id: status,
                label: statusLabel(status),
                badge: statusCounts.get(status) ?? 0,
              })),
            ]}
            onSelect={(id) => {
              setStatusFilter(id === "all" ? null : id);
              setPage(1);
            }}
          />
          <div className="camp-search-row">
            <div className="camp-search">
              <SearchField
                label="Search campaigns"
                hideLabel
                placeholder="Search by campaign name, owner or mailbox…"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value);
                  setPage(1);
                }}
              />
            </div>
            {!isRep && owners.length > 1 && (
              <Select
                label="Owner"
                hideLabel
                wrapperClassName="camp-owner-filter"
                value={ownerFilter}
                onChange={(event) => {
                  setOwnerFilter(event.target.value);
                  setPage(1);
                }}
              >
                <option value="">All owners</option>
                {owners.map((email) => (
                  <option key={email} value={email}>
                    {email}
                  </option>
                ))}
              </Select>
            )}
            <Select
              label="Sort by"
              wrapperClassName="camp-sort"
              value={sort}
              onChange={(event) => {
                setSort(event.target.value as CampaignSort);
                setPage(1);
              }}
            >
              {CAMPAIGN_SORTS.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </Select>
            {filtering && (
              <Button variant="tertiary" size="sm" onClick={clearFilters}>
                Clear filters
              </Button>
            )}
          </div>
        </div>
      )}

      {allRows.length > 0 && rows.length === 0 && (
        <div className="card ui-empty-card">
          <EmptyState
            title="No campaigns match."
            description="Change the search or the status filter to see more."
            action={
              <Button size="sm" onClick={clearFilters}>
                Clear filters
              </Button>
            }
          />
        </div>
      )}

      {rows.length > 0 && (
        <section className="card ui-table-card camp-card" aria-label="Campaigns list">
          {isAdmin && rows.some((campaign) => campaign.status === "waiting_for_approval") && (
            <p className="table-legend">
              Highlighted rows have leads waiting for your approval.
            </p>
          )}
          <div className="campaign-table-scroll">
            <table className={`data-table ui-data-table ${BANDED_TABLE_CLASS}`}>
              <caption className="visually-hidden">Campaigns</caption>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col" className="camp-col-fit">Status</th>
                  <th scope="col" className="camp-col-fit">Owner</th>
                  <th scope="col" className="camp-col-fit">Mailbox</th>
                  <th scope="col" className="camp-col-fit camp-col-num">Eligible / selected</th>
                  <th scope="col" className="camp-col-fit camp-col-num">Excluded</th>
                  <th scope="col" className="camp-col-fit">Target date (planned)</th>
                  <th scope="col" className="camp-col-fit">Created</th>
                  <th scope="col" className="camp-col-fit">Action</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((campaign) => {
                  const action = rowActionFor(campaign, campaign.owner.id === currentUser.id);
                  return (
                  <tr
                    key={campaign.id}
                    className={
                      isAdmin && campaign.status === "waiting_for_approval"
                        ? "campaign-row-awaiting-approval"
                        : undefined
                    }
                  >
                    <td>
                      <Link className="ui-table-title-link" href={`/campaigns/${campaign.id}`}>
                        {campaign.name}
                      </Link>
                    </td>
                    <td className="camp-col-fit">
                      <span className={`${campaignStatusBadgeClass(campaign.status)} camp-status-badge`}>
                        <ReviewIcon kind={campaignStatusIcon(campaign.status)} size={14} />
                        {statusLabel(campaign.status)}
                      </span>
                    </td>
                    <td className="camp-col-fit">{campaign.owner.email}</td>
                    {/* The sender mailbox (T-245); the display name shows on hover when it adds
                        something, and a dash means no mailbox is chosen yet. */}
                    <td
                      className="camp-col-fit"
                      title={
                        campaign.mailbox_display_name &&
                        campaign.mailbox_display_name !== campaign.mailbox_email
                          ? campaign.mailbox_display_name
                          : undefined
                      }
                    >
                      {campaign.mailbox_email ?? "—"}
                    </td>
                    <td className="camp-col-fit camp-col-num">
                      {campaign.eligible_count} / {campaign.lead_count}
                    </td>
                    <td className="camp-col-fit camp-col-num">{campaign.excluded_count}</td>
                    <td className="camp-col-fit">
                      {formatDate(campaign.target_completion_date)}
                    </td>
                    <td className="camp-col-fit">{formatDate(campaign.created_at)}</td>
                    <td className="camp-col-fit camp-col-action">
                      <span className="camp-actions">
                        <ButtonLink
                          size="sm"
                          href={action.href}
                          aria-label={`${action.label} ${campaign.name}`}
                        >
                          {action.label}
                        </ButtonLink>
                        <CampaignRowMenu
                          campaignName={campaign.name}
                          items={rowMenuItems(campaign)}
                        />
                      </span>
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <NumberedPager
            noun={["campaign", "campaigns"]}
            pagination={{
              page: currentPage,
              pageSize: CAMPAIGN_LIST_PAGE_SIZE,
              total: rows.length,
              onPageChange: setPage,
            }}
          />
        </section>
      )}
    </section>
  );
}
