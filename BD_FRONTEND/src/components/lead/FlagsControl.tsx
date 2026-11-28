"use client";

/**
 * The status flags control for one lead (task M3-B2, D-101).
 *
 * Needed so a BD user can mark a lead as Qualified, Handed off, an existing customer, in
 * conversation, a partner or a competitor, and see which marks are set and since when. The
 * lead page (M3-B5) places this component; until then it stands alone. It only calls the
 * generated client and shows the server's answer: every checkbox is shown to every signed-in
 * user and the server allows or refuses (a refusal appears as a message). The server also
 * rejects a repeated set and applies the effect on eligibility.
 */
import { useEffect, useState } from "react";

import {
  clearFlagPeoplePersonIdFlagsFlagTypeDelete,
  listFlagsPeoplePersonIdFlagsGet,
  setFlagPeoplePersonIdFlagsPost,
  type FlagResponse,
  type LeadStatusFlagType,
} from "@/lib/api-client";
import { FLAG_OPTIONS } from "@/lib/lead/flags";
import { formatDate } from "@/lib/optouts/optouts";
import { describeReviewFailure } from "@/lib/quality/review";

// onChange (optional) fires after a flag was set or cleared, so a parent can refresh anything
// that depends on the flags (the lead page reloads the eligibility panel, M3-B7).
type Props = Readonly<{ personId: string; onChange?: () => void }>;
type Loaded = Readonly<{ key: string; items: FlagResponse[] | null; error: string | null }>;

/** Renders one checkbox per flag, checked when the flag is set, with the date it was set. */
export default function FlagsControl({ personId, onChange }: Props) {
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [items, setItems] = useState<FlagResponse[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const requestKey = `${personId}|${reloadCount}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await listFlagsPeoplePersonIdFlagsGet({ path: { person_id: personId } });
      if (cancelled) return;
      setLoaded({
        key: requestKey,
        items: result.data?.items ?? null,
        error: result.data ? null : describeReviewFailure(result.response?.status, result.error),
      });
      if (result.data) setItems(result.data.items);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [personId, requestKey]);

  const setAt = new Map(items.map((flag) => [flag.flag_type, flag.set_at]));

  async function toggle(flagType: LeadStatusFlagType, nowSet: boolean) {
    setBusy(true);
    setNotice(null);
    const result = nowSet
      ? await setFlagPeoplePersonIdFlagsPost({
          path: { person_id: personId },
          body: { flag_type: flagType },
        })
      : await clearFlagPeoplePersonIdFlagsFlagTypeDelete({
          path: { person_id: personId, flag_type: flagType },
        });
    setBusy(false);
    if (!result.data) {
      setNotice(describeReviewFailure(result.response?.status, result.error));
      // The lead is gone or the flag changed elsewhere: show the truth again.
      if (result.response?.status === 404 || result.response?.status === 409) {
        setReloadCount((count) => count + 1);
      }
      return;
    }
    setItems(result.data.items);
    onChange?.();
  }

  return (
    <fieldset className="flags-control" disabled={loading && loaded === null}>
      <legend>Status flags</legend>
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {notice && (
        <p className="notice notice-error" role="alert">
          {notice}
        </p>
      )}
      <ul className="flags-list">
        {FLAG_OPTIONS.map((option) => {
          const since = setAt.get(option.value);
          return (
            <li key={option.value}>
              <label>
                <input
                  type="checkbox"
                  checked={since !== undefined}
                  disabled={busy}
                  onChange={(e) => void toggle(option.value, e.target.checked)}
                />{" "}
                {option.label}
              </label>
              {since !== undefined && <span> since {formatDate(since)}</span>}
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}
