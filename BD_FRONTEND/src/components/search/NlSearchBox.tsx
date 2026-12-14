"use client";

/**
 * The natural-language search box of the Leads screen (task M3-A6, plan section 9).
 *
 * Needed so BD can type "CFOs at pharma companies in Karnataka" instead of ticking filters. It
 * hands the interpreted filters to the screen, which shows them in the filter panel and applies
 * them at once; the user can still edit them and press "Apply filters" again. Filter fields the
 * server could not apply are listed under the box, but unmatched words are not shown. If AI search
 * fails, a plain message appears and everything else on the screen keeps working. It holds no
 * business rule: the server proposes and validates the filters.
 */
import { useId, useState, type KeyboardEvent } from "react";

import styles from "@/components/search/search.module.css";
import FilterSection from "@/components/ui/FilterSection";
import Button from "@/components/ui/Button";
import SearchField from "@/components/ui/SearchField";
import type { FilterSet } from "@/lib/search/filters";
import {
  MAX_NL_QUERY_LENGTH,
  describeNotices,
  interpretQuery,
  isInterpretable,
} from "@/lib/search/nl-search";

type Props = Readonly<{
  /** Receives the interpreted filters; the screen puts them in the draft, unapplied. */
  onInterpreted: (filters: FilterSet) => void;
}>;

/** Renders the sentence input (Enter interprets it) and what happened. */
export default function NlSearchBox({ onInterpreted }: Props) {
  const inputId = useId();
  const hintId = useId();
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [notices, setNotices] = useState<string[] | null>(null);

  async function interpret() {
    setBusy(true);
    setFailure(null);
    setNotices(null);
    const outcome = await interpretQuery(query);
    setBusy(false);
    if (!outcome.ok) {
      setFailure(outcome.message);
      return;
    }
    onInterpreted(outcome.filters);
    setNotices(describeNotices(outcome.droppedFields));
  }

  /** T-258: Enter runs the interpretation the Interpret button used to run. */
  function handleKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") {
      setQuery(""); // Esc clears the focused field (T-260)
      return;
    }
    if (e.key !== "Enter") return;
    e.preventDefault(); // never submit a surrounding form or trigger Apply filters
    if (e.nativeEvent.isComposing) return; // Enter confirming an IME candidate is not "search"
    if (isInterpretable(query) && !busy) void interpret();
  }

  return (
    <FilterSection inline title="Search by sentence" regionLabel="Search by sentence">
      <div className={styles.cardBody}>
        <form
          className={styles.stack}
          onSubmit={(e) => e.preventDefault()} // Enter is handled on the input (handleKeyDown)
        >
          <SearchField
            id={inputId}
            label="Describe who you are looking for"
            placeholder="CFOs at pharma companies in Karnataka"
            aria-describedby={hintId}
            maxLength={MAX_NL_QUERY_LENGTH}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          {/* The button does what Enter does; it is disabled, with the reason shown, while the box is empty. */}
          <Button
            variant="primary"
            disabled={!isInterpretable(query) || busy}
            disabledReason={busy ? "Searching…" : "Type a sentence to search"}
            loading={busy}
            onClick={() => void interpret()}
          >
            Search
          </Button>
          {!isInterpretable(query) && (
            <p className={styles.hint}>Type a sentence, then press Search or Enter.</p>
          )}
          <span id={hintId} className="visually-hidden">
            Press Enter to interpret.
          </span>
          {busy && (
            <p className={styles.hint} role="status">
              Interpreting…
            </p>
          )}
        </form>

        {failure && (
          <p className={styles.notice} role="alert">
            {failure}
          </p>
        )}
        {notices && (
          <div aria-live="polite">
            <p className={styles.hint}>
              Filters applied. Edit them below if needed, then press Apply filters again.
            </p>
            {notices.map((line) => (
              <p key={line} className={styles.hint}>
                {line}
              </p>
            ))}
          </div>
        )}
      </div>
    </FilterSection>
  );
}
