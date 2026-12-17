"use client";

/**
 * The review list (tasks M4-B5, T-275, T-222, T-211, T-535): one expandable row per campaign, with
 * status cards on top.
 *
 * Needed so a rep or admin sees every campaign that has drafted sequences, finds the ones waiting
 * for them first, narrows the list with a status card or a search (campaign, lead or company),
 * sorts it, and opens one row to peek at its first sequence (Lead details, Email preview,
 * Validation results) before going to Review or the campaign. The chosen card, search text, sort
 * and open rows are remembered for this browser tab, so coming back from a draft finds the list
 * as it was left. Holds no rule: the server decides who may see what and the counts are the
 * sequences the queue endpoint returned. With `campaignId` (/review?campaign=...) the page shows
 * that one campaign open, with its per-lead table. Loading, empty, no-match and error states use
 * the shared components.
 */
import { useState } from "react";

import CampaignReviewRowList from "@/components/review/CampaignReviewRowList";
import ReviewStatusCards from "@/components/review/ReviewStatusCards";
import ButtonLink from "@/components/ui/ButtonLink";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import PageHeader from "@/components/ui/PageHeader";
import SearchField from "@/components/ui/SearchField";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import Button from "@/components/ui/Button";
import NumberedPager from "@/components/ui/NumberedPager";
import { useCurrentUser } from "@/lib/auth-context";
import {
  buildCampaignRows,
  pageOfRows,
  parseSort,
  REVIEW_PAGE_SIZE,
  sortCampaignRows,
  SORT_OPTIONS,
  STATUS_CARDS,
  type StatusCardId,
} from "@/lib/review/campaign-rows";
import { actionStatusesFor, matchesQuery } from "@/lib/review/review";
import { useCampaignInfo, useReviewQueue } from "@/lib/review/use-review";
import { useReviewView } from "@/lib/review/use-review-view";

/** Renders the list, for one campaign when `campaignId` is given. */
export default function ReviewQueue({ campaignId }: Readonly<{ campaignId?: string }>) {
  const { items, total, error, loading, reload } = useReviewQueue(campaignId);
  const campaignInfo = useCampaignInfo();
  const role = useCurrentUser().role;
  const [view, setView] = useReviewView(`review-list-view:${campaignId ?? "all"}`);
  const [page, setPage] = useState(1);

  if (loading) {
    return (
      <section className="ui-page review-queue-page">
        <PageHeader title="Review" />
        <Skeleton label="Loading…" lines={6} />
      </section>
    );
  }
  if (error) {
    return (
      <section className="ui-page review-queue-page">
        <PageHeader title="Review" />
        <ErrorState title="Couldn't load the review list" message={error} onRetry={reload} />
      </section>
    );
  }

  // Search narrows first, so every card count matches what the card would show.
  const searched = items.filter((item) => matchesQuery(item, view.query));
  const status = STATUS_CARDS.some((card) => card.id === view.status) ? view.status : "all";
  const visible = status === "all" ? searched : searched.filter((item) => item.status === status);
  const counts = Object.fromEntries(
    STATUS_CARDS.map((card) => [
      card.id,
      card.id === "all" ? searched.length : searched.filter((item) => item.status === card.id).length,
    ]),
  ) as Record<StatusCardId, number>;
  const sort = parseSort(view.sort);
  const rows = sortCampaignRows(
    buildCampaignRows(visible, items, campaignInfo, actionStatusesFor(role)),
    sort,
  );
  const shown = pageOfRows(rows, page, REVIEW_PAGE_SIZE);
  const filtering = view.query.trim() !== "" || status !== "all";
  // Rows the person has not toggled yet start closed; the single-campaign view is always open.
  const defaultOpenIds = campaignId ? rows.map((row) => row.campaignId) : [];
  const openIds = view.openIds ?? defaultOpenIds;
  const toggle = (id: string, open: boolean) =>
    setView({ openIds: open ? [...openIds, id] : openIds.filter((other) => other !== id) });
  /** A new filter, search or sort starts again at the first page. */
  const change = (patch: Parameters<typeof setView>[0]) => {
    setPage(1);
    setView(patch);
  };

  return (
    <section className="ui-page review-queue-page">
      <PageHeader
        title="Review"
        description={
          total === 0
            ? "Nothing to review yet. Drafted email sequences appear here once a campaign finishes writing."
            : `${total.toLocaleString("en-US")} email sequence${total === 1 ? "" : "s"}${campaignId ? " in this campaign" : ""}. Open one to read and edit it.`
        }
        actions={
          campaignId && <ButtonLink href={`/campaigns/${campaignId}`}>Back to the campaign</ButtonLink>
        }
      />

      {total === 0 ? (
        <EmptyState
          title="Nothing to review yet"
          description="Drafted email sequences appear here once a campaign finishes writing."
          action={<ButtonLink href="/campaigns">Go to campaigns</ButtonLink>}
        />
      ) : (
        <>
          <ReviewStatusCards counts={counts} active={status} onSelect={(id) => change({ status: id })} />
          <div className="review-toolbar">
            <div className="review-search">
              <SearchField
                label="Search campaigns"
                hideLabel
                placeholder="Search campaigns by name, lead or company…"
                value={view.query}
                onChange={(event) => change({ query: event.target.value })}
              />
            </div>
            <Select
              label="Sort by"
              wrapperClassName="review-sort"
              value={sort}
              onChange={(event) => change({ sort: event.target.value })}
            >
              {SORT_OPTIONS.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </Select>
          </div>
          {total > items.length && (
            <p className="notice notice-info" role="status">
              Showing the first {items.length.toLocaleString("en-US")} of {total.toLocaleString("en-US")} sequences.
            </p>
          )}
          {rows.length === 0 ? (
            <EmptyState
              title="No campaigns match"
              description={filtering ? "Try another status card or a different search." : undefined}
              action={
                filtering ? (
                  <Button variant="secondary" onClick={() => change({ status: "all", query: "" })}>
                    Clear filters
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <>
              <CampaignReviewRowList
                rows={shown}
                openIds={openIds}
                onToggle={toggle}
                campaignView={Boolean(campaignId)}
              />
              <NumberedPager
                noun={["campaign", "campaigns"]}
                pagination={{
                  page: Math.min(page, Math.max(1, Math.ceil(rows.length / REVIEW_PAGE_SIZE))),
                  pageSize: REVIEW_PAGE_SIZE,
                  total: rows.length,
                  onPageChange: setPage,
                }}
              />
            </>
          )}
        </>
      )}
    </section>
  );
}
