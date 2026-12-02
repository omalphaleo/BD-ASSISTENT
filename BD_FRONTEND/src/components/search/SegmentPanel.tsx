"use client";

/**
 * The saved segments panel on the Leads search page (task M3-A4, D-009, D-098).
 *
 * Needed so BD can save the filters they are using under a name, reuse them later with one click
 * and share them with the team. Segments are private to their owner unless shared; only the owner
 * sees Rename, Share and Delete, but the server decides and re-checks every change. Applying a
 * segment hands its filters to the screen, which runs the search like any other Apply. A segment
 * whose saved filters are no longer supported is listed with Apply switched off. Names are shown
 * as plain text and never as HTML. The "Your segments" list is folded by default (T-194): its
 * heading is a button with a chevron and the number of segments, and a click shows or hides them.
 */
import { useState } from "react";

import styles from "@/components/search/search.module.css";
import type { SegmentResponse } from "@/lib/api/types.gen";
import type { FilterSet } from "@/lib/search/filters";
import {
  MAX_SEGMENT_NAME_LENGTH,
  groupSegments,
  isSaveableName,
  ownerLabel,
} from "@/lib/search/segments";
import { useSegments } from "@/lib/search/use-segments";

/** Heading of the foldable list of the caller's own segments. */
const YOUR_SEGMENTS = "Your segments";

/** One row: the name, who shared it, and the actions the caller may use. */
function SegmentRow({
  segment,
  busy,
  onApply,
  onRename,
  onToggleShare,
  onDelete,
}: Readonly<{
  segment: SegmentResponse;
  busy: boolean;
  onApply: (filters: FilterSet) => void;
  onRename: (id: string, name: string) => Promise<boolean>;
  onToggleShare: (segment: SegmentResponse) => void;
  onDelete: (id: string) => Promise<boolean>;
}>) {
  const [renaming, setRenaming] = useState(false);
  const [draftName, setDraftName] = useState(segment.name);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const isShared = segment.visibility === "shared";

  async function saveRename() {
    if (await onRename(segment.id, draftName)) setRenaming(false);
  }

  return (
    <li className={styles.segmentCard}>
      {renaming ? (
        <span className={styles.stack}>
          <input
            type="text"
            className={styles.input}
            aria-label={`New name for ${segment.name}`}
            maxLength={MAX_SEGMENT_NAME_LENGTH}
            value={draftName}
            onChange={(e) => setDraftName(e.target.value)}
          />
          <button
            type="button"
            className={styles.secondary}
            disabled={busy || !isSaveableName(draftName)}
            onClick={() => void saveRename()}
          >
            Save name
          </button>
          <button
            type="button"
            className={styles.secondary}
            onClick={() => setRenaming(false)}
          >
            Cancel
          </button>
        </span>
      ) : (
        <span className={styles.segmentTop}>
          <span className={styles.segmentName}>
            <strong>{segment.name}</strong>
            {!segment.can_edit && (
              <span className={styles.hint}>{ownerLabel(segment)}</span>
            )}
          </span>
          <span className={isShared ? "badge badge-ok" : "badge"}>
            {isShared ? "Shared" : "Private"}
          </span>
        </span>
      )}

      {!segment.filters_valid && (
        <p className={styles.error} role="status">
          This segment uses filters that are no longer supported, so it cannot
          be applied.
        </p>
      )}

      <span className={styles.segmentActions}>
        <button
          type="button"
          className={`${styles.primary} ${styles.apply}`}
          disabled={!segment.filters_valid || busy}
          onClick={() => segment.filters && onApply(segment.filters)}
          aria-label={`Apply segment ${segment.name}`}
        >
          Apply
        </button>
        {segment.can_edit && !renaming && !confirmingDelete && (
          // Rename, share and delete live in a "•••" menu so every card keeps one tidy row.
          <details className={styles.menu}>
            <summary
              className={styles.menuButton}
              aria-label={`More actions for ${segment.name}`}
            >
              •••
            </summary>
            {/* Any click on an action closes the menu again. */}
            <div
              className={styles.menuList}
              onClick={(event) =>
                event.currentTarget.closest("details")?.removeAttribute("open")
              }
            >
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setDraftName(segment.name);
                  setRenaming(true);
                }}
                aria-label={`Rename segment ${segment.name}`}
              >
                Rename
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => onToggleShare(segment)}
                aria-label={`${isShared ? "Make private" : "Share with the team"}: ${segment.name}`}
              >
                {isShared ? "Make private" : "Share with the team"}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setConfirmingDelete(true)}
                aria-label={`Delete segment ${segment.name}`}
              >
                Delete
              </button>
            </div>
          </details>
        )}
        {segment.can_edit && confirmingDelete && (
          <span className={styles.confirmDelete}>
            <span className={styles.hint}>Delete this segment?</span>
            <button
              type="button"
              className={styles.secondary}
              disabled={busy}
              onClick={() => void onDelete(segment.id)}
              aria-label={`Confirm delete of ${segment.name}`}
            >
              Yes, delete
            </button>
            <button
              type="button"
              className={styles.secondary}
              onClick={() => setConfirmingDelete(false)}
            >
              Keep
            </button>
          </span>
        )}
      </span>
    </li>
  );
}

/** Renders the save form and the two segment lists. `filters` is what the screen has applied. */
export default function SegmentPanel({
  filters,
  onApply,
}: Readonly<{ filters: FilterSet; onApply: (filters: FilterSet) => void }>) {
  const { segments, error, busy, create, update, remove } = useSegments();
  const [name, setName] = useState("");
  const [share, setShare] = useState(false);
  const [yourOpen, setYourOpen] = useState(false);

  async function save() {
    const saved = await create(
      name.trim(),
      filters,
      share ? "shared" : "private",
    );
    if (saved) {
      setName("");
      setShare(false);
    }
  }

  const groups = groupSegments(segments ?? []);

  return (
    <section className={styles.panel} aria-label="Saved segments">
      <div className={styles.panelHead}>
        <strong>Saved segments</strong>
      </div>
      <div className={styles.cardBody}>
        <form
          className={styles.stack}
          onSubmit={(e) => {
            e.preventDefault();
            if (isSaveableName(name)) void save();
          }}
        >
          <label className={styles.fieldLabel}>
            <span>Segment name</span>
            <input
              type="text"
              className={styles.input}
              maxLength={MAX_SEGMENT_NAME_LENGTH}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className={styles.option}>
            <input
              type="checkbox"
              checked={share}
              onChange={(e) => setShare(e.target.checked)}
            />
            <span>Share with the team</span>
          </label>
          <p className={styles.hint}>
            Segments are private unless you share them.
          </p>
          <button
            type="submit"
            className={`${styles.secondary} ${styles.fullWidth}`}
            disabled={busy || !isSaveableName(name)}
          >
            Save current filters
          </button>
        </form>

        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        {segments === null && !error && (
          <p className={styles.hint}>Loading segments…</p>
        )}
        {segments !== null && segments.length === 0 && (
          <p className={styles.hint}>No saved segments yet.</p>
        )}

        {[
          { title: YOUR_SEGMENTS, items: groups.editable },
          { title: "Shared by colleagues", items: groups.sharedByOthers },
        ].map(
          ({ title, items }) =>
            items.length > 0 && (
              <div key={title}>
                {title === YOUR_SEGMENTS ? (
                  <h3>
                    <button
                      type="button"
                      className={styles.groupToggle}
                      aria-expanded={yourOpen}
                      onClick={() => setYourOpen((current) => !current)}
                    >
                      <span>
                        {title}
                        <span className={styles.count}>{items.length}</span>
                      </span>
                      <svg
                        className={`${styles.chevron} ${yourOpen ? styles.chevronOpen : ""}`}
                        width="14"
                        height="14"
                        viewBox="0 0 16 16"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.75"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M6 3.5 10.5 8 6 12.5" />
                      </svg>
                    </button>
                  </h3>
                ) : (
                  <h3>{title}</h3>
                )}
                {(title !== YOUR_SEGMENTS || yourOpen) && (
                  <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
                    {items.map((segment) => (
                      <SegmentRow
                        key={segment.id}
                        segment={segment}
                        busy={busy}
                        onApply={onApply}
                        onRename={(id, next) =>
                          update(id, { name: next.trim() })
                        }
                        onToggleShare={(s) =>
                          void update(s.id, {
                            visibility:
                              s.visibility === "shared" ? "private" : "shared",
                          })
                        }
                        onDelete={remove}
                      />
                    ))}
                  </ul>
                )}
              </div>
            ),
        )}
      </div>
    </section>
  );
}
