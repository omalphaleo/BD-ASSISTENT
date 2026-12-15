"use client";

/**
 * One Settings text box with AI assist, Edit and Save controls at the right of its label line.
 *
 * Needed so every Voice and Segment profile box is read-only until the admin clicks Edit, and is
 * saved on its own with that box's Save (T-252). The card supplies AI assist before Edit when
 * available; saving still goes through `onSave`, and the server enforces who may save.
 */
import { useId, useState, type ReactNode } from "react";

type Props = Readonly<{
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** Puts the box back to its last saved text (Cancel). */
  onRevert: () => void;
  /** Saves this box only; resolves true when the server accepted it, so editing can close. */
  onSave: () => Promise<boolean>;
  /** True when the box differs from its last saved text; Save is disabled otherwise. */
  dirty: boolean;
  busy: boolean;
  rows?: number;
  /** Small note next to the label, such as the "AI will update" badge. */
  badge?: ReactNode;
  /** Extra classes on the wrapper, such as the tall-box sizing and the AI-changed outline. */
  className?: string;
  /** AI assist and related actions, placed before Edit. */
  beforeEdit?: ReactNode;
}>;

/** Label row (name left, AI assist/Edit/Save right) above a text box that unlocks with Edit. */
export default function EditableField({
  label,
  value,
  onChange,
  onRevert,
  onSave,
  dirty,
  busy,
  rows = 2,
  badge,
  className = "",
  beforeEdit,
}: Props) {
  const [editing, setEditing] = useState(false);
  const inputId = useId();

  function toggleEdit() {
    if (editing) onRevert();
    setEditing(!editing);
  }

  async function handleSave() {
    if (await onSave()) setEditing(false);
  }

  return (
    <div className={`field editable-field ${className}`}>
      <div className="field-label-row editable-field-head">
        {/* T-228: AI assist sits right beside the label; Edit and Save stay at the right end. */}
        <span className="editable-field-title">
          <label htmlFor={inputId}>
            {label}
            {badge}
          </label>
          {beforeEdit}
        </span>
        <span className="editable-field-actions">
          <button
            type="button"
            className="button button-secondary button-small"
            aria-label={`${editing ? "Cancel editing" : "Edit"} ${label}`}
            disabled={busy}
            onClick={toggleEdit}
          >
            {editing ? "Cancel" : "Edit"}
          </button>
          <button
            type="button"
            className="button button-small"
            aria-label={`Save ${label}`}
            disabled={busy || !dirty}
            onClick={() => void handleSave()}
          >
            Save
          </button>
        </span>
      </div>
      <textarea
        id={inputId}
        rows={rows}
        value={value}
        readOnly={!editing}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}
