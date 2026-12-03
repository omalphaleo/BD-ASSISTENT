"use client";

/**
 * The campaign list: every campaign the signed-in user may see (task M4-B2).
 *
 * Needed so a rep finds their campaigns and their progress, and managers and admins can follow
 * every campaign read-only (they also see the owner). The "New campaign" link is shown to
 * reps only, because only a rep creates campaigns (the server refuses everyone else too).
 * The screen only calls the generated client and shows the server's answer.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import { useCurrentUser } from "@/lib/auth-context";
import { listCampaignsCampaignsGet, type CampaignListResponse } from "@/lib/campaigns/api";
import { describeCampaignFailure, formatDate, statusLabel } from "@/lib/campaigns/campaigns";

type Loaded = Readonly<{ data: CampaignListResponse | null; error: string | null }>;

/** Renders the campaigns table with a link to each campaign and to the creation wizard. */
export default function CampaignList() {
  const isRep = useCurrentUser().role === "rep";
  const [loaded, setLoaded] = useState<Loaded | null>(null);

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
  }, []);

  const rows = loaded?.data?.items ?? [];
  return (
    <section className="fit-page">
      <h1>Campaigns</h1>
      <p>
        A campaign sends a three-email sequence to the eligible leads of a saved segment. Drafts
        are written for you to review before anything is sent.
      </p>
      {isRep && (
        <p>
          <Link className="button" href="/campaigns/new">
            New campaign
          </Link>
        </p>
      )}

      {loaded === null && <p aria-live="polite">Loading…</p>}
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {loaded?.data && rows.length === 0 && <p>No campaigns yet.</p>}

      {rows.length > 0 && (
        <div className="fit-scroll">
        <table className="data-table">
          <caption className="visually-hidden">Campaigns</caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Status</th>
              <th scope="col">Owner</th>
              <th scope="col">Eligible / selected</th>
              <th scope="col">Excluded</th>
              <th scope="col">Target date (planned)</th>
              <th scope="col">Created</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((campaign) => (
              <tr key={campaign.id}>
                <td>
                  <Link href={`/campaigns/${campaign.id}`}>{campaign.name}</Link>
                </td>
                <td>
                  <span className="badge">{statusLabel(campaign.status)}</span>
                </td>
                <td>{campaign.owner.email}</td>
                <td>
                  {campaign.eligible_count} / {campaign.lead_count}
                </td>
                <td>{campaign.excluded_count}</td>
                <td>{formatDate(campaign.target_completion_date)}</td>
                <td>{formatDate(campaign.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </section>
  );
}
