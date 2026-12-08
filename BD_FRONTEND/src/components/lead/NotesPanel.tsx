"use client";

/**
 * The notes panel of one lead: read and add notes (task M3-B4).
 *
 * Needed so a BD user sees what colleagues wrote about a lead and can add a note before
 * contacting the person. The lead page (M3-B5) places this component; until then it stands
 * alone. It only calls the generated client and shows the server's answer: the form is shown to
 * every signed-in user and the server allows or refuses; a blank note is rejected by the server.
 */
import { useEffect, useState, type FormEvent } from "react";

import {
  addNotePeoplePersonIdNotesPost,
  listNotesPeoplePersonIdNotesGet,
  type NoteListResponse,
} from "@/lib/api-client";
import { formatDate } from "@/lib/optouts/optouts";
import { describeReviewFailure } from "@/lib/quality/review";

type Props = Readonly<{ personId: string }>;
type Loaded = Readonly<{ key: string; data: NoteListResponse | null; error: string | null }>;

/** Renders the add-note form and the notes, newest first. */
export default function NotesPanel({ personId }: Props) {
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [body, setBody] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const requestKey = `${personId}|${reloadCount}`;
  const loading = loaded?.key !== requestKey;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await listNotesPeoplePersonIdNotesGet({
        path: { person_id: personId },
        query: { limit: 50, offset: 0 },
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

  async function handleAdd(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
    const result = await addNotePeoplePersonIdNotesPost({
      path: { person_id: personId },
      body: { body },
    });
    setBusy(false);
    if (!result.data) {
      setNotice(describeReviewFailure(result.response?.status, result.error));
      return;
    }
    setBody("");
    setReloadCount((count) => count + 1);
  }

  const items = loaded?.data?.items ?? [];

  return (
    <section aria-label="Notes">
      <h2>Notes</h2>
      <form className="lead-note-form" onSubmit={(e) => void handleAdd(e)} aria-label="Add note">
        <label className="field">
          <span>New note</span>
          <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={3} />
        </label>
        <div className="lead-note-actions">
          <button className="button" type="submit" disabled={busy}>
            Add note
          </button>
        </div>
      </form>
      {notice && (
        <p className="notice notice-error" role="alert">
          {notice}
        </p>
      )}
      {loaded?.error && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && loaded?.data && items.length === 0 && <p>No notes yet.</p>}
      {items.length > 0 && (
        <ul className="notes-list">
          {items.map((note) => (
            <li key={note.id}>
              <p>{note.body}</p>
              <small>
                {note.author_email} · {formatDate(note.created_at)}
              </small>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
