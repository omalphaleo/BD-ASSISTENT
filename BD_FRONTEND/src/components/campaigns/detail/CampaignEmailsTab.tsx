"use client";

/**
 * The Emails tab of one campaign: its emails per contact, each with Edit or View.
 *
 * Needed because emails belong to ONE campaign (T-236). It reads the campaign's existing job queue
 * endpoint (recipient, step, subject, status, and `editable`, which the server decides) and opens
 * the existing Monitor editor (`InspectEditor`, built on the Review email card) inside a Dialog for
 * the chosen email, so no editor code is copied and saving works as on the Monitor page: a save
 * flags the campaign for admin approval on the server. "Edit" shows when the server says the email
 * is editable, otherwise "View" opens the same editor read-only. Drafts that are not scheduled yet
 * are not in the queue; they are reviewed at "Review the drafts".
 */
import { useEffect, useState } from "react";

import InspectEditor from "@/components/monitor/InspectEditor";
import Button from "@/components/ui/Button";
import DataTable, { type Column } from "@/components/ui/DataTable";
import Dialog from "@/components/ui/Dialog";
import EmptyState from "@/components/ui/EmptyState";
import Skeleton from "@/components/ui/Skeleton";
import { describeCampaignFailure } from "@/lib/campaigns/campaigns";
import {
  getQueueCampaignsCampaignIdQueueGet,
  type QueueResponse,
  type QueueRow,
} from "@/lib/monitor/api";
import { messageBadgeClass, messageStatusLabel, QUEUE_PAGE_SIZE } from "@/lib/monitor/monitor";

/** Renders the campaign's emails table and the editor dialog. */
export default function CampaignEmailsTab({ campaignId }: Readonly<{ campaignId: string }>) {
  const [page, setPage] = useState(1);
  const [queue, setQueue] = useState<QueueResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [reloadCount, setReloadCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await getQueueCampaignsCampaignIdQueueGet({
          path: { campaign_id: campaignId },
          query: { status: "all", limit: QUEUE_PAGE_SIZE, offset: (page - 1) * QUEUE_PAGE_SIZE },
        });
        if (cancelled) return;
        if (result.data) {
          setQueue(result.data);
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
  }, [campaignId, page, reloadCount]);

  const columns: readonly Column<QueueRow>[] = [
    {
      key: "recipient",
      header: "Contact",
      cell: (row) => (
        <>
          {row.recipient_name}
          <br />
          <span className="muted">{row.recipient_address}</span>
        </>
      ),
    },
    { key: "step", header: "Step", cell: (row) => row.step },
    { key: "subject", header: "Subject", cell: (row) => row.subject ?? "—" },
    {
      key: "status",
      header: "Status",
      cell: (row) => (
        <span className={messageBadgeClass(row.status)}>{messageStatusLabel(row.status)}</span>
      ),
    },
    {
      key: "action",
      header: "Email",
      cell: (row) => (
        <Button size="sm" aria-haspopup="dialog" onClick={() => setOpenId(row.message_id)}>
          {row.editable ? "Edit" : "View"}
        </Button>
      ),
    },
  ];

  if (error && !queue) {
    return (
      <p className="notice notice-error" role="alert">
        {error}
      </p>
    );
  }
  if (!queue) return <Skeleton label="Loading…" lines={5} />;

  return (
    <section className="camp-detail-tab" aria-label="Campaign emails">
      <div className="card ui-table-card camp-card">
        <DataTable
          caption="Emails of this campaign"
          columns={columns}
          rows={queue.items}
          rowId={(row) => row.message_id}
          noun={["email", "emails"]}
          pagination={{
            page,
            pageSize: QUEUE_PAGE_SIZE,
            total: queue.total,
            onPageChange: setPage,
            variant: "numbered",
          }}
          empty={
            <EmptyState
              title="No emails are scheduled yet."
              description="Drafts are reviewed with “Review the drafts” on the Overview tab."
            />
          }
        />
      </div>
      {openId && (
        <Dialog title="Email" size="form" closeLabel="Close" onClose={() => setOpenId(null)}>
          <InspectEditor
            key={openId}
            campaignId={campaignId}
            messageId={openId}
            onClose={() => setOpenId(null)}
            onSaved={() => {
              setOpenId(null);
              setReloadCount((count) => count + 1);
            }}
            onRemoved={() => {
              setOpenId(null);
              setReloadCount((count) => count + 1);
            }}
          />
        </Dialog>
      )}
    </section>
  );
}
