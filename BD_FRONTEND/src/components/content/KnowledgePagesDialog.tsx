"use client";

/**
 * The "Pages" view of a website source (task T-613): which pages were read and what happened.
 *
 * Needed so an admin can see why a page is missing (skipped by robots.txt, not HTML, too large),
 * which ones failed and which disappeared since the last crawl. It lists the source's pages from
 * the server, 25 at a time, with loading, empty and error states. Never shows page text: the API
 * sends only the address, the state, a fixed-wording reason and the last fetch time.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import styles from "./KnowledgeSources.module.css";

import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import DataTable, { type Column } from "@/components/ui/DataTable";
import Dialog from "@/components/ui/Dialog";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import { formatDateTime } from "@/lib/content/config";
import {
  listKnowledgeSourcePagesKnowledgeSourcesSourceIdPagesGet,
  PAGE_LIST_SIZE,
  PAGE_STATE,
  type PageListResponse,
  type PageResponse,
} from "@/lib/content/knowledgeSources";
import { describeContentFailure } from "@/lib/content/messages";

/** Renders the dialog for one website source. */
export default function KnowledgePagesDialog({
  sourceId,
  sourceName,
  onClose,
}: Readonly<{ sourceId: string; sourceName: string; onClose: () => void }>) {
  const [page, setPage] = useState(1);
  const [data, setData] = useState<PageListResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const load = useCallback(
    async (pageNumber: number) => {
      setError(null);
      setData(null);
      const result = await listKnowledgeSourcePagesKnowledgeSourcesSourceIdPagesGet({
        path: { source_id: sourceId },
        query: { limit: PAGE_LIST_SIZE, offset: (pageNumber - 1) * PAGE_LIST_SIZE },
      });
      if (!mounted.current) return;
      if (result.data) setData(result.data);
      else setError(describeContentFailure(result.response?.status, result.error));
    },
    [sourceId],
  );

  useEffect(() => {
    void load(page);
  }, [load, page]);

  const columns: readonly Column<PageResponse>[] = [
    {
      key: "url",
      header: "Page",
      // One line; the full address stays readable in the title attribute.
      cell: (row) => (
        <span title={row.url} className={styles.pageUrl}>
          {row.url}
        </span>
      ),
    },
    {
      key: "state",
      header: "State",
      cell: (row) => <Badge tone={PAGE_STATE[row.state].tone}>{PAGE_STATE[row.state].label}</Badge>,
    },
    { key: "reason", header: "Reason", cell: (row) => row.reason ?? "—" },
    {
      key: "fetched",
      header: "Last fetched",
      cell: (row) => (row.last_fetched_at ? formatDateTime(row.last_fetched_at) : "—"),
    },
  ];

  return (
    <Dialog
      title={`Pages of ${sourceName}`}
      description="What the last crawl did with each page. Skipped, failed and vanished pages show the reason."
      size="wide"
      onClose={onClose}
      closeLabel="Close"
      footer={
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      {error ? (
        <ErrorState message={error} onRetry={() => void load(page)} />
      ) : (
        <DataTable
          caption="Website pages"
          columns={columns}
          rows={data?.items ?? []}
          rowId={(row) => row.id}
          loading={data === null}
          noun={["page", "pages"]}
          pagination={{
            page,
            pageSize: PAGE_LIST_SIZE,
            total: data?.total ?? 0,
            onPageChange: setPage,
            variant: "numbered",
          }}
          empty={
            <EmptyState
              title="No pages yet."
              description="The crawl has not recorded any page. Pages appear here while the website is read."
            />
          }
        />
      )}
    </Dialog>
  );
}
