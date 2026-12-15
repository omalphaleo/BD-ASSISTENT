"use client";

/**
 * A filter section with a text box that adds search terms one at a time (task M3-A3).
 *
 * Needed for the free-text filters (job title, company name), which the server matches by
 * "contains" and which have no list of values to tick. Added terms appear as removable chips.
 * Folds like the other filter sections (T-195). T-224: the inner label repeats the fold header, so it is visually hidden. T-258: there is no Add button; Enter in the box adds
 * the term (the same add() the button used), clears the box and keeps focus there. T-227: with
 * `bare` it renders without the fold (the cascading Filter by flyout names it already). Holds no rule;
 * the parent decides what to do with the list.
 */
import { useId, useRef, useState } from "react";

import FoldSection from "@/components/search/FoldSection";
import styles from "@/components/search/search.module.css";

/** Renders the box (Enter adds a term) and the terms added so far. */
export default function TermInput({
  label,
  placeholder,
  terms,
  onAdd,
  onRemove,
  bare = false,
}: Readonly<{
  label: string;
  /** Example value shown greyed inside the empty box (never mentions Enter). */
  placeholder: string;
  terms: readonly string[];
  onAdd: (term: string) => void;
  onRemove: (term: string) => void;
  /** No folding section around the box: used inside a flyout whose row already names the filter. */
  bare?: boolean;
}>) {
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const hintId = useId();

  function add() {
    if (text.trim() === "") return;
    onAdd(text);
    setText("");
    inputRef.current?.focus(); // ready for the next term
  }

  const body = (
    <>
      <label className={styles.fieldLabel}>
        {/* The fold header above already shows this text, so the label is only visually hidden (T-224): it still names the input for screen readers. */}
        <span className="visually-hidden">{label}</span>
        <span className={styles.termRow}>
          <input
            ref={inputRef}
            type="text"
            className={styles.input}
            placeholder={placeholder}
            aria-describedby={hintId}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setText(""); // Esc clears the focused field (T-260)
                return;
              }
              if (e.key !== "Enter") return;
              e.preventDefault(); // Enter adds the term; it must not submit the surrounding form
              if (e.nativeEvent.isComposing) return; // Enter confirming an IME candidate is not "add"
              add();
            }}
          />
        </span>
      </label>
      <span id={hintId} className="visually-hidden">
        Press Enter to add.
      </span>
      {terms.length > 0 && (
        <div className={styles.chipRow}>
          {terms.map((term) => (
            <button
              key={term}
              type="button"
              className={styles.chip}
              aria-label={`Remove ${label.toLowerCase()} ${term}`}
              onClick={() => onRemove(term)}
            >
              {term} <span className={styles.chipRemove}>✕</span>
            </button>
          ))}
        </div>
      )}
    </>
  );
  return bare ? <div className={styles.flyoutBody}>{body}</div> : <FoldSection title={label} count={terms.length}>{body}</FoldSection>;
}
