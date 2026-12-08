"use client";

/**
 * The lead page: everything stored about one person, with the actions on it (tasks M3-B5, M3-B6).
 *
 * Needed so a BD user sees a lead in one place: name, company, owner, the raw facts (last
 * contact, replied, bounced), addresses, phones, profiles, an opt-out banner, status flags,
 * notes, contact history with the same-account note, the timeline, and the admin erase action.
 * The page shows the stored facts and does not decide eligibility: the "can this lead be
 * contacted?" panel (M3-B7) shows the server's answer. It only calls the generated client and
 * shows the server's answer; every control is shown to every signed-in user and the server
 * allows or refuses.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import {
  getPersonPeoplePersonIdGet,
  type ErasureResponse,
  type PersonRecordResponse,
} from "@/lib/api-client";
import { useOptionalCurrentUser } from "@/lib/auth-context";
import { describeErasure, fullName, placeOf } from "@/lib/lead/record";
import { formatDate } from "@/lib/optouts/optouts";
import { describeReviewFailure } from "@/lib/quality/review";

import AssignControl from "./AssignControl";
import ContactHistoryPanel from "./ContactHistoryPanel";
import EligibilityPanel from "./EligibilityPanel";
import EraseAction from "./EraseAction";
import FlagsControl from "./FlagsControl";
import NotesPanel from "./NotesPanel";
import TimelinePanel from "./TimelinePanel";

type Props = Readonly<{ personId: string }>;
type Loaded = Readonly<{ key: string; data: PersonRecordResponse | null; error: string | null }>;

/** Renders the lead, or a message when it does not exist or was just erased. */
export default function LeadPage({ personId }: Props) {
  // A rep sees who owns the lead but cannot assign it; the server refuses it too (T-353).
  const role = useOptionalCurrentUser()?.role;
  const [reloadCount, setReloadCount] = useState(0);
  // Bumped when a flag changes: flags can block contact, so the eligibility panel must ask again.
  const [eligibilityReloads, setEligibilityReloads] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [erased, setErased] = useState<ErasureResponse | null>(null);

  const requestKey = `${personId}|${reloadCount}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await getPersonPeoplePersonIdGet({ path: { person_id: personId } });
      if (cancelled) return;
      setLoaded({
        key: requestKey,
        data: result.data ?? null,
        error: result.data ? null : describeReviewFailure(result.response?.status, result.error),
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [personId, requestKey]);

  if (erased) {
    return (
      <div>
        <h1>Lead erased</h1>
        <p className="notice notice-success" role="status">
          {describeErasure(erased.removed_counts, erased.opt_outs_added)}
        </p>
        <p>
          <Link href="/leads">Back to leads</Link>
        </p>
      </div>
    );
  }

  if (loading) return <p aria-live="polite">Loading…</p>;
  const lead = loaded?.data;
  if (!lead) {
    return (
      <div>
        <h1>Lead</h1>
        <p className="notice notice-error" role="alert">
          {loaded?.error}
        </p>
      </div>
    );
  }

  const place = placeOf(lead);

  return (
    <div className="lead-page">
      <header className="lead-page-header">
        <h1>{fullName(lead)}</h1>
        <p>
          {[lead.title, lead.seniority, lead.department].filter(Boolean).join(" · ") ||
            "No job details"}
          {lead.company && (
            <>
              {" at "}
              <Link href={`/companies/${lead.company.id}`}>{lead.company.name}</Link>
            </>
          )}
        </p>
      </header>
      {lead.opted_out_addresses.length > 0 && (
        <p className="notice notice-error" role="status">
          Opted out: {lead.opted_out_addresses.join(", ")} must never be contacted.
        </p>
      )}

      <EligibilityPanel personId={personId} reloadKey={reloadCount + eligibilityReloads} />

      <section aria-label="Facts">
        <h2>Facts</h2>
        <dl className="facts">
          <dt>Last contacted</dt>
          <dd>{formatDate(lead.last_contacted_at)}</dd>
          <dt>Replied</dt>
          <dd>{lead.replied_at ? formatDate(lead.replied_at) : "No reply"}</dd>
          <dt>Email bounced</dt>
          <dd>{lead.email_bounced ? "Yes" : "No"}</dd>
          <dt>Location</dt>
          <dd>{place ?? "—"}</dd>
          <dt>Time zone</dt>
          <dd>{lead.timezone ?? "—"}</dd>
          <dt>Source status</dt>
          <dd>{[lead.source_status, lead.source_stage].filter(Boolean).join(" / ") || "—"}</dd>
          {/* "Lists" in the import file: the source lists (tags) the lead came from, D-074. */}
          <dt title="The lists this lead was on in the file it was imported from">Source lists</dt>
          <dd>{lead.lists.length > 0 ? lead.lists.join(", ") : "—"}</dd>
          <dt>Added</dt>
          <dd>{formatDate(lead.created_at)}</dd>
        </dl>
      </section>

      <section aria-label="Contact details">
        <h2>Contact details</h2>
        {lead.emails.length === 0 && <p>No email address.</p>}
        <ul>
          {lead.emails.map((email) => (
            <li key={email.address}>
              {email.address} ({email.type}, {email.verification_status}
              {email.is_primary ? ", primary" : ""}
              {email.is_invalid ? ", invalid" : ""})
            </li>
          ))}
          {lead.phones.map((phone) => (
            <li key={phone.number}>
              {phone.number}
              {phone.type ? ` (${phone.type})` : ""}
            </li>
          ))}
          {lead.social_profiles.map((profile) => (
            <li key={profile.url}>
              {profile.network}: {profile.url}
            </li>
          ))}
        </ul>
      </section>

      <AssignControl
        readOnly={role === "rep"}
        personId={personId}
        ownerEmail={lead.owner_email}
        onAssigned={() => setReloadCount((count) => count + 1)}
      />
      <FlagsControl personId={personId} onChange={() => setEligibilityReloads((n) => n + 1)} />
      <NotesPanel personId={personId} />
      <ContactHistoryPanel personId={personId} />
      <TimelinePanel personId={personId} />
      <EraseAction personId={personId} onErased={setErased} />
    </div>
  );
}
