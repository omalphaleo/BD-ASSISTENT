"use client";

/**
 * Admin-only assigned-lead view for one completed import.
 *
 * Needed to review the current rep ownership and contact-history counts without coupling the
 * section to the separately hidden unmatched-owner assignment panel. The API calculates counts
 * and enforces access; this component only presents summaries, filters and pages.
 */
import { useEffect, useState } from "react";

import "@/lib/api-client";
import { getAssignedLeadsImportsImportIdAssignedLeadsGet } from "@/lib/api/sdk.gen";
import type {
  AssignedLeadResponse,
  AssignedRepSummaryResponse,
  ImportAssignedLeadsResponse,
} from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";

type StatusFilter = "all" | "done" | "pending";

const PAGE_SIZE = 25;
const FILTERS: readonly StatusFilter[] = ["all", "done", "pending"];

type Props = Readonly<{ importId: string }>;

/** Displays a lead name without leaving an empty value when the source has no first name. */
function leadName(lead: AssignedLeadResponse): string {
  return [lead.first_name, lead.last_name].filter(Boolean).join(" ");
}

/** Displays rep counts and a filtered, paged list of the selected rep's leads. */
export default function AssignedLeadsPanel({ importId }: Props) {
  const [response, setResponse] = useState<ImportAssignedLeadsResponse | null>(null);
  const [selectedRep, setSelectedRep] = useState<string | null>(null);
  const [status, setStatus] = useState<StatusFilter>("all");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError(null);
      const result = await getAssignedLeadsImportsImportIdAssignedLeadsGet({
        path: { import_id: importId },
        query: selectedRep
          ? { owner_id: selectedRep, status, limit: PAGE_SIZE, offset }
          : undefined,
      });
      if (cancelled) return;
      if (result.data) setResponse(result.data);
      else setError(errorMessage(result.error, result.response));
      setLoading(false);
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [importId, offset, selectedRep, status]);

  if (response === null) {
    return error ? <p role="alert">{error}</p> : <p>Loading assigned leads…</p>;
  }

  const reps: AssignedRepSummaryResponse[] = response.reps;
  const leads: AssignedLeadResponse[] = response.items;
  const total = response.total;

  function selectRep(repId: string) {
    setLoading(true);
    setSelectedRep(repId);
    setStatus("all");
    setOffset(0);
  }

  return (
    <section aria-labelledby="assigned-leads-title">
      <h3 id="assigned-leads-title">Assigned</h3>
      {error && <p role="alert">{error}</p>}
      {reps.length === 0 ? (
        <p>No leads from this import are currently assigned.</p>
      ) : (
        <>
          <table>
            <thead>
              <tr>
                <th scope="col">Rep</th>
                <th scope="col">Assigned</th>
                <th scope="col">Done</th>
                <th scope="col">Pending</th>
              </tr>
            </thead>
            <tbody>
              {reps.map((rep) => (
                <tr key={rep.id}>
                  <th scope="row">
                    <button
                      className={
                        selectedRep === rep.id ? "button" : "button button-secondary"
                      }
                      type="button"
                      aria-label={`View leads for ${rep.email}`}
                      aria-pressed={selectedRep === rep.id}
                      onClick={() => selectRep(rep.id)}
                    >
                      {rep.email}
                    </button>
                    {!rep.is_active && <span className="badge badge-warn">Inactive</span>}
                  </th>
                  <td>{rep.assigned}</td>
                  <td>{rep.done}</td>
                  <td>{rep.pending}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {selectedRep && (
            <div aria-live="polite">
              <h4>
                Leads assigned to {reps.find((rep) => rep.id === selectedRep)?.email ?? "rep"}
              </h4>
              <div role="group" aria-label="Filter assigned leads">
                {FILTERS.map((filter) => (
                  <button
                    key={filter}
                    className={status === filter ? "button" : "button button-secondary"}
                    type="button"
                    aria-pressed={status === filter}
                    onClick={() => {
                      setLoading(true);
                      setStatus(filter);
                      setOffset(0);
                    }}
                  >
                    {filter === "all" ? "All" : filter === "done" ? "Done" : "Pending"}
                  </button>
                ))}
              </div>
              {loading ? (
                <p>Loading leads…</p>
              ) : total === 0 ? (
                <p>No leads match this filter.</p>
              ) : (
                <>
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Lead</th>
                        <th scope="col">Email</th>
                        <th scope="col">Company</th>
                        <th scope="col">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {leads.map((lead) => (
                        <tr key={lead.id}>
                          <th scope="row">{leadName(lead) || "Unnamed lead"}</th>
                          <td>{lead.email ?? "—"}</td>
                          <td>{lead.company_name ?? "—"}</td>
                          <td>
                            <span className={lead.done ? "badge badge-ok" : "badge badge-warn"}>
                              {lead.done ? "Done" : "Pending"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <nav className="pager" aria-label="Assigned lead pages">
                    <span>
                      Showing {offset + 1}-{Math.min(offset + PAGE_SIZE, total)} of {total}
                    </span>
                    <button
                      className="button button-secondary"
                      type="button"
                      disabled={offset === 0}
                      onClick={() => {
                        setLoading(true);
                        setOffset(Math.max(0, offset - PAGE_SIZE));
                      }}
                    >
                      Previous
                    </button>
                    <button
                      className="button button-secondary"
                      type="button"
                      disabled={offset + PAGE_SIZE >= total}
                      onClick={() => {
                        setLoading(true);
                        setOffset(offset + PAGE_SIZE);
                      }}
                    >
                      Next
                    </button>
                  </nav>
                </>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
