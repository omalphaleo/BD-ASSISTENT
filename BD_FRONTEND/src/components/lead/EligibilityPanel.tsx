"use client";

/**
 * The "why can't I contact this person?" panel of the lead page (task M3-B7, step I1).
 *
 * Needed so a BD user sees at once whether a lead may be contacted and, if not, every reason
 * (opted out, replied, cooling off, ...). It only calls the generated client and shows the
 * server's answer; the eligibility rules live in the backend, and the panel is shown to every
 * signed-in user (the server allows or refuses).
 */
import { useEffect, useState } from "react";

import { getEligibilityPeoplePersonIdEligibilityGet, type EligibilityResponse } from "@/lib/api-client";
import { reasonText, warningText } from "@/lib/lead/eligibility";
import { describeReviewFailure } from "@/lib/quality/review";

type Props = Readonly<{ personId: string; reloadKey?: number }>;
type Loaded = Readonly<{ key: string; data: EligibilityResponse | null; error: string | null }>;

/** Renders "May be contacted" or the list of reasons, plus any non-blocking cautions. */
export default function EligibilityPanel({ personId, reloadKey = 0 }: Props) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  const requestKey = `${personId}|${reloadKey}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await getEligibilityPeoplePersonIdEligibilityGet({
        path: { person_id: personId },
      });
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

  return (
    <section aria-label="Can this lead be contacted?">
      <h2>Can this lead be contacted?</h2>
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {!loading && loaded?.data && (
        <>
          {loaded.data.eligible ? (
            <p className="notice notice-success" role="status">
              May be contacted.
            </p>
          ) : (
            <div className="notice notice-error" role="status">
              <p>Not eligible to be contacted:</p>
              <ul>
                {loaded.data.reasons.map((code) => (
                  <li key={code}>{reasonText(code)}</li>
                ))}
              </ul>
            </div>
          )}
          {loaded.data.warnings.length > 0 && (
            <ul className="muted">
              {loaded.data.warnings.map((code) => (
                <li key={code}>{warningText(code)}</li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
