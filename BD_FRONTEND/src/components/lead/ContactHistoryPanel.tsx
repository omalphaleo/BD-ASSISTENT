"use client";

/**
 * The contact history of one lead, with the same-account note (task M3-B4, D-026, D-027).
 *
 * Needed so a rep sees who contacted a lead and when, and is told when a colleague is already
 * engaging the same company, before reaching out. The lead page (M3-B5) places this component;
 * until then it stands alone. It only calls the generated client and shows the server's answer;
 * it decides nothing about who counts as engaging the company.
 */
import { useEffect, useState } from "react";

import {
  getContactHistoryPeoplePersonIdContactHistoryGet,
  getSameAccountNotePeoplePersonIdSameAccountGet,
  type ContactHistoryResponse,
  type SameAccountResponse,
} from "@/lib/api-client";
import { describeContact, sameAccountMessage } from "@/lib/lead/history";
import { formatDate } from "@/lib/optouts/optouts";
import { describeReviewFailure } from "@/lib/quality/review";

type Props = Readonly<{ personId: string }>;
type Loaded = Readonly<{
  key: string;
  history: ContactHistoryResponse | null;
  account: SameAccountResponse | null;
  error: string | null;
}>;

/** Renders the same-account note (when there is one) and the contacts, newest first. */
export default function ContactHistoryPanel({ personId }: Props) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const [history, account] = await Promise.all([
        getContactHistoryPeoplePersonIdContactHistoryGet({
          path: { person_id: personId },
          query: { limit: 50, offset: 0 },
        }),
        getSameAccountNotePeoplePersonIdSameAccountGet({ path: { person_id: personId } }),
      ]);
      if (cancelled) return;
      const failed = !history.data ? history : !account.data ? account : null;
      setLoaded({
        key: personId,
        history: history.data ?? null,
        account: account.data ?? null,
        error: failed ? describeReviewFailure(failed.response?.status, failed.error) : null,
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [personId]);

  const loading = loaded?.key !== personId;
  const items = loaded?.history?.items ?? [];
  const message = sameAccountMessage(loaded?.account?.colleagues.map((c) => c.email) ?? []);

  return (
    <section aria-label="Contact history">
      <h2>Contact history</h2>
      {message && (
        <p className="notice notice-info" role="status">
          {message}
        </p>
      )}
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && loaded?.history && items.length === 0 && <p>No contact yet.</p>}
      {items.length > 0 && (
        <ul className="history-list">
          {items.map((entry) => (
            <li key={entry.id}>
              {formatDate(entry.occurred_at)} · {describeContact(entry)}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
