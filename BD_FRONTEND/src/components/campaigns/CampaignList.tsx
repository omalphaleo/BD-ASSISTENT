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
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import Button from "@/components/ui/Button";
import ButtonLink from "@/components/ui/ButtonLink";
import EmptyState from "@/components/ui/EmptyState";
import PageHeader from "@/components/ui/PageHeader";
import Skeleton from "@/components/ui/Skeleton";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";
import { useCurrentUser } from "@/lib/auth-context";
import { listCampaignsCampaignsGet, type CampaignListResponse } from "@/lib/campaigns/api";
import {
  ADMIN_LIST_REFRESH_MS,
  campaignStatusBadgeClass,
  describeCampaignFailure,
  formatDate,
  statusLabel,
} from "@/lib/campaigns/campaigns";

type Loaded = Readonly<{ data: CampaignListResponse | null; error: string | null }>;

/** Renders the campaigns table with a link to each campaign and to the creation wizard. */
export default function CampaignList() {
  const role = useCurrentUser().role;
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

  const rows = loaded?.data?.items ?? [];
  return (
    <section className="ui-page">
      <PageHeader
        title="Campaigns"
        description="A campaign sends a three-email sequence to the eligible leads of a saved segment. Drafts are written for you to review before anything is sent."
        actions={
          isRep && (
            <ButtonLink variant="primary" href="/campaigns/new">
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

      {rows.length > 0 && (
        <section className="card ui-table-card" aria-label="Campaigns list">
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
                  <th scope="col">Status</th>
                  <th scope="col">Owner</th>
                  <th scope="col">Mailbox</th>
                  <th scope="col">Eligible / selected</th>
                  <th scope="col">Excluded</th>
                  <th scope="col">Target date (planned)</th>
                  <th scope="col">Created</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((campaign) => (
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
                    <td>
                      <span className={campaignStatusBadgeClass(campaign.status)}>
                        {statusLabel(campaign.status)}
                      </span>
                    </td>
                    <td>{campaign.owner.email}</td>
                    {/* The sender mailbox (T-245); the display name shows on hover when it adds
                        something, and a dash means no mailbox is chosen yet. */}
                    <td
                      title={
                        campaign.mailbox_display_name &&
                        campaign.mailbox_display_name !== campaign.mailbox_email
                          ? campaign.mailbox_display_name
                          : undefined
                      }
                    >
                      {campaign.mailbox_email ?? "—"}
                    </td>
                    <td>
                      {campaign.eligible_count} / {campaign.lead_count}
                    </td>
                    <td>{campaign.excluded_count}</td>
                    <td className="ui-nowrap">
                      {formatDate(campaign.target_completion_date)}
                    </td>
                    <td className="ui-nowrap">{formatDate(campaign.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </section>
  );
}
