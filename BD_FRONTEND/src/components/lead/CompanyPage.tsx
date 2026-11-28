"use client";

/**
 * The company page: a company's facts, generic channels and its people (task M3-B5).
 *
 * Needed so a BD user can see a whole account: what the company is, how to reach it in general,
 * and every person at it with a link to their lead page. It only calls the generated client and
 * shows the server's answer.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import {
  getCompanyCompaniesCompanyIdGet,
  listCompanyPeopleCompaniesCompanyIdPeopleGet,
  type CompanyPeopleResponse,
  type CompanyRecordResponse,
} from "@/lib/api-client";
import { fullName, placeOf } from "@/lib/lead/record";
import { formatDate } from "@/lib/optouts/optouts";
import { describeReviewFailure } from "@/lib/quality/review";

const PAGE_SIZE = 25;

type Props = Readonly<{ companyId: string }>;
type Loaded = Readonly<{
  key: string;
  company: CompanyRecordResponse | null;
  people: CompanyPeopleResponse | null;
  error: string | null;
}>;

/** Renders the company facts, its channels and a paged table of its people. */
export default function CompanyPage({ companyId }: Props) {
  const [offset, setOffset] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  const requestKey = `${companyId}|${offset}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const [company, people] = await Promise.all([
        getCompanyCompaniesCompanyIdGet({ path: { company_id: companyId } }),
        listCompanyPeopleCompaniesCompanyIdPeopleGet({
          path: { company_id: companyId },
          query: { limit: PAGE_SIZE, offset },
        }),
      ]);
      if (cancelled) return;
      const failed = !company.data ? company : !people.data ? people : null;
      setLoaded({
        key: requestKey,
        company: company.data ?? null,
        people: people.data ?? null,
        error: failed ? describeReviewFailure(failed.response?.status, failed.error) : null,
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [companyId, offset, requestKey]);

  if (loading) return <p aria-live="polite">Loading…</p>;
  const company = loaded?.company;
  if (!company) {
    return (
      <div>
        <h1>Company</h1>
        <p className="notice notice-error" role="alert">
          {loaded?.error}
        </p>
      </div>
    );
  }

  const people = loaded?.people?.items ?? [];
  const total = loaded?.people?.total ?? 0;
  const place = placeOf({ city: company.hq_city, state: company.hq_state, country: company.hq_country });

  return (
    <div>
      <h1>{company.name}</h1>
      <p>{company.domain ?? "No website"}</p>

      <section aria-label="Company facts">
        <h2>Facts</h2>
        <dl className="facts">
          <dt>Industry</dt>
          <dd>{company.industry}</dd>
          <dt>Employees</dt>
          <dd>{company.employee_count ?? "—"}</dd>
          <dt>Annual revenue</dt>
          <dd>{company.annual_revenue ?? "—"}</dd>
          <dt>Funding</dt>
          <dd>
            {[company.funding_stage, company.latest_funding_round_type].filter(Boolean).join(" / ") || "—"}
            {company.total_funding ? ` (total ${company.total_funding})` : ""}
            {company.latest_funding_date ? `, latest ${formatDate(company.latest_funding_date)}` : ""}
          </dd>
          <dt>Headquarters</dt>
          <dd>{place ?? "—"}</dd>
          <dt>Founded</dt>
          <dd>{company.founded_year ?? "—"}</dd>
          <dt>Uses Salesforce</dt>
          <dd>{company.uses_salesforce ? "Yes" : "No"}</dd>
          <dt>Technologies</dt>
          <dd>{company.technologies.length > 0 ? company.technologies.join(", ") : "—"}</dd>
          <dt>Keywords</dt>
          <dd>{company.keywords.length > 0 ? company.keywords.join(", ") : "—"}</dd>
        </dl>
      </section>

      {company.channels.length > 0 && (
        <section aria-label="General channels">
          <h2>General channels</h2>
          <ul>
            {company.channels.map((channel) => (
              <li key={`${channel.channel_type}:${channel.value}`}>
                {channel.channel_type}: {channel.value}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-label="People">
        <h2>People ({company.people_total})</h2>
        {loaded?.error && (
          <p className="notice notice-error" role="alert">
            {loaded.error}
          </p>
        )}
        {people.length === 0 && !loaded?.error && <p>No people at this company yet.</p>}
        {people.length > 0 && (
          <table className="data-table">
            <caption className="visually-hidden">People at this company</caption>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Job title</th>
                <th scope="col">Owner</th>
                <th scope="col">Last contacted</th>
              </tr>
            </thead>
            <tbody>
              {people.map((person) => (
                <tr key={person.id}>
                  <td>
                    <Link href={`/leads/${person.id}`}>{fullName(person)}</Link>
                  </td>
                  <td>{person.title ?? "—"}</td>
                  <td>{person.owner_email ?? "Unassigned"}</td>
                  <td>{formatDate(person.last_contacted_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {total > 0 && (
          <nav className="pager" aria-label="People pages">
            <span>
              Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
            </span>
            <button
              className="button button-secondary"
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              Previous
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={offset + PAGE_SIZE >= total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </button>
          </nav>
        )}
      </section>
    </div>
  );
}
