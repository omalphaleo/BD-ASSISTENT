"use client";

/**
 * The review list (tasks M4-B5, T-275, T-222, T-211): drafted email sequences grouped by campaign
 * in shared Accordion panels.
 *
 * Needed so a rep or admin sees every sequence campaign by campaign, finds the ones waiting for
 * them first, narrows the list by status tab or by searching campaign, lead or company, and opens
 * one to read and edit it. The chosen tab, search text and open panels are remembered for this
 * browser tab, so coming back from a draft finds the list as it was left. The list only lists and
 * links: approval is requested per lead on the campaign page (T-224). Holds no rule; the server
 * decides who may see what. Loading, empty, no-match and error states use the shared components.
 */
import CampaignReviewCard from "@/components/review/CampaignReviewCard";
import Button from "@/components/ui/Button";
import ButtonLink from "@/components/ui/ButtonLink";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import PageHeader from "@/components/ui/PageHeader";
import SearchField from "@/components/ui/SearchField";
import Skeleton from "@/components/ui/Skeleton";
import Tabs, { type TabItem } from "@/components/ui/Tabs";
import { useCurrentUser } from "@/lib/auth-context";
import {
  actionStatusesFor,
  GROUP_ORDER,
  groupByCampaign,
  matchesQuery,
  STATUS_LABELS,
} from "@/lib/review/review";
import { useReviewQueue } from "@/lib/review/use-review";
import { useReviewView } from "@/lib/review/use-review-view";

/** Renders the list, for one campaign when `campaignId` is given. */
export default function ReviewQueue({ campaignId }: Readonly<{ campaignId?: string }>) {
  const { items, total, error, loading, reload } = useReviewQueue(campaignId);
  const role = useCurrentUser().role;
  const [view, setView] = useReviewView(`review-list-view:${campaignId ?? "all"}`);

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

  // Search narrows first, so every tab count matches what the tab would show.
  const searched = items.filter((item) => matchesQuery(item, view.query));
  const visible = view.status === "all" ? searched : searched.filter((item) => item.status === view.status);
  const campaigns = groupByCampaign(visible, actionStatusesFor(role));
  const tabs: TabItem[] = [
    { id: "all", label: "All", badge: searched.length },
    ...GROUP_ORDER.map((status) => ({
      id: status,
      label: STATUS_LABELS[status],
      badge: searched.filter((item) => item.status === status).length,
    })),
  ];
  const filtering = view.query.trim() !== "" || view.status !== "all";
  // Panels the person has not toggled yet start open where something waits for them (or the
  // first one, so the page never looks empty); a single-campaign view is always open.
  const defaultOpenIds = campaigns
    .filter((campaign, index) => Boolean(campaignId) || campaign.actionCount > 0 || (index === 0 && !campaigns.some((c) => c.actionCount > 0)))
    .map((campaign) => campaign.campaignId);
  const openIds = view.openIds ?? defaultOpenIds;
  const toggle = (id: string, open: boolean) =>
    setView({ openIds: open ? [...openIds, id] : openIds.filter((other) => other !== id) });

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
        tabs={
          total > 0 ? (
            <Tabs
              label="Sequence status" look="filter"
              tabs={tabs}
              activeId={view.status}
              onSelect={(status) => setView({ status })}
            />
          ) : undefined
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
          <div className="review-search">
            <SearchField
              label="Search by campaign, lead or company"
              placeholder="Campaign, lead or company"
              value={view.query}
              onChange={(event) => setView({ query: event.target.value })}
            />
          </div>
          {total > items.length && (
            <p className="notice notice-info" role="status">
              Showing the first {items.length.toLocaleString("en-US")} of {total.toLocaleString("en-US")} sequences.
            </p>
          )}
          {campaigns.length === 0 ? (
            <EmptyState
              title="No sequences match"
              description={filtering ? "Try another status tab or a different search." : undefined}
              action={
                filtering ? (
                  <Button variant="secondary" onClick={() => setView({ status: "all", query: "" })}>
                    Clear filters
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <div className="review-campaign-list">
              {campaigns.map((campaign) => (
                <CampaignReviewCard
                  key={campaign.campaignId}
                  campaign={campaign}
                  open={openIds.includes(campaign.campaignId)}
                  onToggle={(open) => toggle(campaign.campaignId, open)}
                />
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}
