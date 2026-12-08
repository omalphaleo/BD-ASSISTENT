"use client";

/**
 * The owner control of one lead: shows the owner and lets a manager or admin change it (M3-B5).
 *
 * Needed so the lead page can assign an owner without going through the Unassigned list. It
 * only calls the generated client and shows the server's answer: the control is shown to every
 * signed-in user and the server allows or refuses (a refusal appears as a message); the server
 * also checks that the owner is an active user. The owner list reuses the existing
 * assignable-users call.
 */
import { useEffect, useState } from "react";

import {
  assignOwnerPeoplePersonIdOwnerPost,
  getAssignableUsersImportsAssignableUsersGet,
  type AssignableUserResponse,
} from "@/lib/api-client";
import { assignedNotice } from "@/lib/lead/assignment";
import { describeReviewFailure } from "@/lib/quality/review";

type Props = Readonly<{
  personId: string;
  ownerEmail: string | null;
  /** Called after a successful assignment so the page can reload the lead. */
  onAssigned: () => void;
  /** True for a rep: only the owner is shown, with no picker (reps do not assign leads). */
  readOnly?: boolean;
}>;
type Notice = Readonly<{ kind: "success" | "error"; text: string }>;

/** Renders the current owner, an owner picker and the Assign button. */
export default function AssignControl({
  personId,
  ownerEmail,
  onAssigned,
  readOnly = false,
}: Props) {
  const [owners, setOwners] = useState<AssignableUserResponse[]>([]);
  const [ownerId, setOwnerId] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (readOnly) return; // a rep never picks an owner, so the list is not needed
    let cancelled = false;
    async function load() {
      const result = await getAssignableUsersImportsAssignableUsersGet();
      if (!cancelled && result.data) setOwners(result.data);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [readOnly]);

  async function assign() {
    setBusy(true);
    setNotice(null);
    const result = await assignOwnerPeoplePersonIdOwnerPost({
      path: { person_id: personId },
      body: ownerEmail
        ? { owner_id: ownerId, confirm_reassign: true }
        : { owner_id: ownerId },
    });
    setBusy(false);
    if (!result.data) {
      setNotice({
        kind: "error",
        text: describeReviewFailure(result.response?.status, result.error),
      });
      return;
    }
    setNotice({
      kind: "success",
      text: assignedNotice(result.data.assigned, result.data.unchanged),
    });
    onAssigned();
  }

  if (readOnly) {
    return (
      <section aria-label="Owner">
        <h2>Owner</h2>
        <p>{ownerEmail ?? "Unassigned"}</p>
      </section>
    );
  }

  return (
    <section aria-label="Owner">
      <h2>Owner</h2>
      <p>{ownerEmail ?? "Unassigned"}</p>
      <div className="toolbar">
        <label className="field">
          <span>Assign to</span>
          <select value={ownerId} onChange={(e) => setOwnerId(e.target.value)}>
            <option value="">Choose a user…</option>
            {owners.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {candidate.email}
              </option>
            ))}
          </select>
        </label>
        <button
          className="button"
          type="button"
          disabled={busy || ownerId === ""}
          onClick={() => void assign()}
        >
          Assign
        </button>
      </div>
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}
    </section>
  );
}
