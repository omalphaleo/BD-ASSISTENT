"use client";

/**
 * The saved-segment rename editor, in the shared EditorModal layout (T-595).
 *
 * Needed so renaming a segment looks like the other edit dialogs: the name box on the left and a
 * read-only live preview (name, who can see it, the saved filter rules as chips) beside it. A
 * segment has no version history, so there are two columns and no history pane. It changes no
 * rule: the caller owns the rename call; the name must still be saveable (`isSaveableName`) and
 * the server re-checks who may rename.
 */
import styles from "@/components/search/search.module.css";
import Button from "@/components/ui/Button";
import EditorModal, { SaveIcon } from "@/components/ui/EditorModal";
import modalStyles from "@/components/ui/EditorModal.module.css";
import type { SegmentResponse } from "@/lib/api/types.gen";
import { activeChips } from "@/lib/search/filters";
import { MAX_SEGMENT_NAME_LENGTH, isSaveableName, ownerLabel } from "@/lib/search/segments";

/** Renders the modal; mount it only while the rename is open. */
export default function SegmentEditorModal({
  segment,
  draftName,
  busy,
  onNameChange,
  onSave,
  onCancel,
}: Readonly<{
  segment: SegmentResponse;
  draftName: string;
  busy: boolean;
  onNameChange: (name: string) => void;
  onSave: () => void;
  onCancel: () => void;
}>) {
  const isShared = segment.visibility === "shared";
  const chips = segment.filters_valid && segment.filters ? activeChips(segment.filters) : [];
  const shownName = draftName.trim() === "" ? segment.name : draftName.trim();

  return (
    <EditorModal
      title={segment.name}
      description="Rename segment"
      closeLabel="Close"
      onClose={onCancel}
      // Unsaved typing must not be lost to a stray click outside; Escape, X and Cancel discard it.
      dismissOnBackdrop={draftName === segment.name}
      form={
        <form
          className={modalStyles.formStack}
          aria-label={`Rename ${segment.name}`}
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy && isSaveableName(draftName)) onSave();
          }}
        >
          <input
            type="text"
            className={styles.input}
            aria-label={`New name for ${segment.name}`}
            maxLength={MAX_SEGMENT_NAME_LENGTH}
            value={draftName}
            onChange={(event) => onNameChange(event.target.value)}
          />
        </form>
      }
      preview={
        <div className={modalStyles.card}>
          <div>
            <p className={modalStyles.cardTitle}>{shownName}</p>
            <p className={modalStyles.cardMeta}>
              {isShared ? "Shared" : "Private"}
              {segment.can_edit ? "" : ` · ${ownerLabel(segment)}`}
            </p>
          </div>
          <dl className={modalStyles.fieldList}>
            <div>
              <dt>Filter rules</dt>
              <dd>
                {chips.length === 0 ? (
                  <span className="empty-value">No filter rules</span>
                ) : (
                  <ul className={modalStyles.chipList} aria-label="Saved filter rules">
                    {chips.map((chip) => (
                      <li key={chip.key} className={modalStyles.chipItem}>
                        {chip.label}
                      </li>
                    ))}
                  </ul>
                )}
              </dd>
            </div>
          </dl>
        </div>
      }
      footerEnd={
        <>
          <Button onClick={onCancel}>Cancel</Button>
          <Button variant="primary" disabled={busy || !isSaveableName(draftName)} onClick={onSave}>
            <SaveIcon />
            Save name
          </Button>
        </>
      }
    />
  );
}
