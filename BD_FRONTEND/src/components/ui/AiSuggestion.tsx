"use client";

/**
 * The shared AiSuggestion: shows what the AI proposes, then the person chooses Accept or Discard.
 *
 * Needed because AI text must never overwrite what someone wrote automatically. The current text
 * stays untouched until Accept is pressed; Discard drops the suggestion. The suggestion is read-only
 * text in a labelled region and its arrival is announced politely. The caller supplies the
 * suggestion and what Accept does (usually `setValue(suggestion)`); no API call happens here.
 */
import type { ReactNode } from "react";

import Button from "@/components/ui/Button";
import styles from "@/components/ui/ui.module.css";

/** Renders the suggestion card; render it only while a suggestion exists. */
export default function AiSuggestion({
  label = "AI suggestion",
  suggestion,
  onAccept,
  onDiscard,
}: Readonly<{
  /** Names the region, for example "Suggested subject line". */
  label?: string;
  suggestion: ReactNode;
  onAccept: () => void;
  onDiscard: () => void;
}>) {
  return (
    <section className={styles.aiSuggestion} role="region" aria-label={label} aria-live="polite">
      <p className={styles.aiSuggestionLabel}>{label}</p>
      <div className={styles.aiSuggestionText}>{suggestion}</div>
      <div className={styles.aiSuggestionActions}>
        <Button variant="primary" size="sm" onClick={onAccept}>
          Accept
        </Button>
        <Button variant="secondary" size="sm" onClick={onDiscard}>
          Discard
        </Button>
      </div>
    </section>
  );
}
