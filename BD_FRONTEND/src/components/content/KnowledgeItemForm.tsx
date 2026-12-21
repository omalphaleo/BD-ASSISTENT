"use client";

/**
 * Create and edit form for one knowledge item (task M4-A5, D-088), shown in a dialog (T-619).
 *
 * Needed so an admin can write an item (type, title, body, size and industry tags). The type is
 * chosen only when creating. It only collects values; the parent screen sends them, and the
 * server checks lengths and the lifecycle. Editing an approved item returns it to draft, which
 * the form says before it is saved, because the AI stops using the item until it is approved
 * again. Since T-619 the form lives in the shared Dialog (never inline above the table): the body
 * scrolls while the footer with Save and Cancel stays in view, and a refusal from the server is
 * shown inside the dialog.
 */
import { useState, type FormEvent } from "react";

import styles from "./KnowledgeScreen.module.css";

import Dialog from "@/components/ui/Dialog";

import type {
  IndustryProfileKey,
  KnowledgeItemResponse,
  KnowledgeItemType,
  SizeProfileKey,
} from "@/lib/content/api";
import { INDUSTRY_LABELS, SIZE_LABELS, TYPE_LABELS } from "@/lib/content/knowledge";

/** What the form collects. */
export type ItemFormValues = {
  type: KnowledgeItemType;
  title: string;
  body: string;
  size_tags: SizeProfileKey[];
  industry_tags: IndustryProfileKey[];
};

/** Adds or removes one tag, keeping the other tags. */
function toggle<T extends string>(tags: readonly T[], tag: T, on: boolean): T[] {
  return on ? [...tags.filter((existing) => existing !== tag), tag] : tags.filter((t) => t !== tag);
}

const FORM_ID = "knowledge-item-form";

/** Renders the dialog; `item` is the item being edited, or null when creating a new one. */
export default function KnowledgeItemForm({
  item,
  busy,
  error = null,
  onSave,
  onCancel,
}: Readonly<{
  item: KnowledgeItemResponse | null;
  busy: boolean;
  /** The server's refusal of the last save, shown inside the dialog. */
  error?: string | null;
  onSave: (values: ItemFormValues) => void;
  onCancel: () => void;
}>) {
  const [values, setValues] = useState<ItemFormValues>({
    type: item?.type ?? "solution",
    title: item?.title ?? "",
    body: item?.body ?? "",
    size_tags: item?.size_tags ?? [],
    industry_tags: item?.industry_tags ?? [],
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    onSave(values);
  }

  return (
    <Dialog
      title={item ? "Edit knowledge item" : "New knowledge item"}
      size="form"
      closeLabel="Close"
      dismissOnBackdrop={false}
      onClose={onCancel}
      footer={
        <>
          <button className="button button-secondary" type="button" onClick={onCancel}>
            Cancel
          </button>
          <button className="button" type="submit" form={FORM_ID} disabled={busy}>
            {item ? "Save changes" : "Save as draft"}
          </button>
        </>
      }
    >
      <form
        id={FORM_ID}
        className={styles.itemForm}
        onSubmit={handleSubmit}
        aria-label={item ? "Edit knowledge item" : "New knowledge item"}
      >
        {item?.status === "approved" && (
          <p className="notice notice-warning" role="note">
            Saving a change returns this item to draft. The AI will not use it until it is approved
            again.
          </p>
        )}
        <div className={item ? styles.formRowSingle : styles.formRow}>
          {!item && (
            <label className="field">
              <span>Type</span>
              <select
                value={values.type}
                onChange={(event) =>
                  setValues({ ...values, type: event.target.value as KnowledgeItemType })
                }
              >
                {Object.entries(TYPE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="field">
            <span>Title</span>
            <input
              type="text"
              value={values.title}
              onChange={(event) => setValues({ ...values, title: event.target.value })}
            />
          </label>
        </div>
        <label className="field">
          <span>Text</span>
          <textarea
            rows={6}
            value={values.body}
            onChange={(event) => setValues({ ...values, body: event.target.value })}
          />
        </label>
        <fieldset className="field">
          <legend>Company sizes</legend>
          <div className={styles.checkGroup}>
            {(Object.keys(SIZE_LABELS) as SizeProfileKey[]).map((key) => (
              <label key={key}>
                <input
                  type="checkbox"
                  checked={values.size_tags.includes(key)}
                  onChange={(event) =>
                    setValues({
                      ...values,
                      size_tags: toggle(values.size_tags, key, event.target.checked),
                    })
                  }
                />{" "}
                {SIZE_LABELS[key]}
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className="field">
          <legend>Industries</legend>
          <div className={styles.checkGroup}>
            {(Object.keys(INDUSTRY_LABELS) as IndustryProfileKey[]).map((key) => (
              <label key={key}>
                <input
                  type="checkbox"
                  checked={values.industry_tags.includes(key)}
                  onChange={(event) =>
                    setValues({
                      ...values,
                      industry_tags: toggle(values.industry_tags, key, event.target.checked),
                    })
                  }
                />{" "}
                {INDUSTRY_LABELS[key]}
              </label>
            ))}
          </div>
        </fieldset>
        {error && (
          <p className="notice notice-error" role="alert">
            {error}
          </p>
        )}
      </form>
    </Dialog>
  );
}
