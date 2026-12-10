"use client";

/**
 * The campaign list: every campaign the signed-in user may see (task M4-B2).
 *
 * Header aligns title + subtitle on the left with the New campaign button on the right, and
 * wraps the table inside an elevated card container with color-coded status pills. For an admin
 * the list reloads every 20 seconds and when the tab gets focus, and a campaign with a lead waiting
 * for approval shows the "Approval Requested" status on a green row (T-224). Presentation only:
 * the server's campaign status decides.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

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
      <header className="card ui-page-header">
        <div className="ui-page-header-info">
          <h1 className="ui-page-title">Campaigns</h1>
          <p className="ui-page-subtitle">
            A campaign sends a three-email sequence to the eligible leads of a saved segment. Drafts
            are written for you to review before anything is sent.
          </p>
        </div>
        {isRep && (
          <div className="ui-page-header-actions">
            <Link className="button" href="/campaigns/new">
              New campaign
            </Link>
          </div>
        )}
      </header>

      {loaded === null && <p aria-live="polite">Loading…</p>}
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {loaded?.data && rows.length === 0 && (
        <div className="card ui-empty-card">
          <p className="ui-empty-text">No campaigns yet.</p>
        </div>
      )}

      {rows.length > 0 && (
        <section className="card ui-table-card" aria-label="Campaigns list">
          <div className="campaign-table-scroll">
            <table className="data-table ui-data-table">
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
                        {/* The admin sees an open request as "Approval Requested"; the rep keeps "Waiting for Approval". */}
                        {isAdmin && campaign.status === "waiting_for_approval"
                          ? "Approval Requested"
                          : statusLabel(campaign.status)}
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
