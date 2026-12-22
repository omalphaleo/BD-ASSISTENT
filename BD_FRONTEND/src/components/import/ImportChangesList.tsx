"use client";

/**
 * Paged "what changed in this import" table for the report page (task M2-A5 UI, T-177; D-050).
 *
 * Needed so a user can see, for every lead the import updated, which fields changed and from
 * what to what, without a page-long list: each lead is one compact row and its field changes open
 * on demand. The server pages the data (50 leads per page) and labels the fields; this component
 * shows values as plain text (they come from uploaded files) and only moves between pages and
 * opens rows. It also owns the footer bar (paging plus the host's "back" link). No business rules.
 */
import { useEffect, useState, type ReactNode } from "react";

import "@/lib/api-client";
import { getImportChangesImportsImportIdChangesGet } from "@/lib/api/sdk.gen";
import type { ChangesPageResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import { pageCount, valueText } from "@/lib/import/report";

// Values longer than this start truncated, with a "Show full text" toggle (keywords, technologies).
const LONG_VALUE_LIMIT = 80;

type Props = Readonly<{ importId: string; back?: ReactNode; fit?: boolean }>;
type ChangedLead = ChangesPageResponse["items"][number];

/** One old or new value; very long text is cut until the user asks for all of it. */
function DiffValue({ text }: Readonly<{ text: string }>) {
  const [open, setOpen] = useState(false);
  if (text.length <= LONG_VALUE_LIMIT) return <>{text}</>;
  return (
    <>
      {open ? text : `${text.slice(0, LONG_VALUE_LIMIT)}…`}{" "}
      <button type="button" className="preview-toggle" onClick={() => setOpen(!open)}>
        {open ? "Show less" : "Show full text"}
      </button>
    </>
  );
}

/** One lead: a compact summary row and, when opened, a Field | Old → New sub-table. */
function ChangedLeadRows({ lead }: Readonly<{ lead: ChangedLead }>) {
  const [open, setOpen] = useState(false);
  const count = lead.changes.length;
  const panelId = `changes-${lead.person_id}`;

  return (
    <>
      <tr>
        <td>
          <strong>{lead.name}</strong>
          {lead.email && <div className="muted">{lead.email}</div>}
        </td>
        <td>
          <span className="badge">
            {count} {count === 1 ? "field" : "fields"} changed
          </span>
        </td>
        <td>
          <button
            type="button"
            className="button button-secondary button-small button-compact"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={() => setOpen(!open)}
          >
            {open ? "Hide changes ▴" : "View changes ▾"}
          </button>
        </td>
      </tr>
      {open && (
        <tr id={panelId} className="changes-detail">
          <td colSpan={3}>
            <table className="changes-diff">
              <thead>
                <tr>
                  <th scope="col">Field</th>
                  <th scope="col">Old value</th>
                  <th scope="col">New value</th>
                </tr>
              </thead>
              <tbody>
                {lead.changes.map((change) => (
                  <tr key={change.field}>
                    <th scope="row">{change.label}</th>
                    <td>
                      <DiffValue text={valueText(change.old)} />
                    </td>
                    <td>
                      → <DiffValue text={valueText(change.new)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </td>
        </tr>
      )}
    </>
  );
}

/** Renders the changes table of one page and the footer bar with paging and `back`. */
export default function ImportChangesList({ importId, back, fit = false }: Props) {
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ChangesPageResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await getImportChangesImportsImportIdChangesGet({
        path: { import_id: importId },
        query: { page },
      });
      if (cancelled) return;
      if (result.data) {
        setData(result.data);
        setError(null);
      } else {
        setError(errorMessage(result.error, result.response));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [importId, page]);

  const pages = data ? pageCount(data.total, data.page_size) : 1;

  return (
    // `fit` (the report's Leads updated card view): the table scrolls inside, the pager stays below.
    <div className={fit ? "fit-page" : undefined}>
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p>Loading the changes…</p>}
      {data && data.total === 0 && <p>This import did not change any existing lead.</p>}
      {data && data.total > 0 && (
        <div className="table-wrap fit-scroll">
          <table className="data-table changes-table" aria-label="Changed leads">
            <thead>
              <tr>
                <th scope="col">Lead</th>
                <th scope="col">Fields updated</th>
                <th scope="col">Details</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((lead) => (
                <ChangedLeadRows key={lead.person_id} lead={lead} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="footer-bar">
        {data && data.total > 0 ? (
          <div className="pager">
            <button
              type="button"
              className="button button-secondary"
              disabled={page <= 1}
              onClick={() => setPage(page - 1)}
            >
              Previous
            </button>
            <span>
              Page {data.page} of {pages} ({data.total} leads)
            </span>
            <button
              type="button"
              className="button button-secondary"
              disabled={page >= pages}
              onClick={() => setPage(page + 1)}
            >
              Next
            </button>
          </div>
        ) : (
          <span />
        )}
        {back}
      </div>
    </div>
  );
}
