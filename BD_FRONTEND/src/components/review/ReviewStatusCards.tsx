"use client";

/**
 * The status cards at the top of the Review list (T-535): icon, label and a big count each.
 *
 * Needed so a rep or admin sees at a glance how many sequences wait in each state and narrows the
 * list with one click. They replace the old status tabs and work the same way: a click filters the
 * list, the chosen card is highlighted and pressed again it stays chosen (the "All campaigns" card
 * clears the filter). The counts come from the caller; the cards hold no rule.
 */
import ReviewIcon from "@/components/review/ReviewIcons";
import { STATUS_CARDS, type StatusCardId } from "@/lib/review/campaign-rows";

/** Renders the row of cards; `counts` has a number for every card id. */
export default function ReviewStatusCards({
  counts,
  active,
  onSelect,
}: Readonly<{
  counts: Readonly<Record<StatusCardId, number>>;
  active: string;
  onSelect: (id: StatusCardId) => void;
}>) {
  return (
    <nav className="review-status-cards" aria-label="Sequence status">
      {STATUS_CARDS.map((card) => {
        const count = counts[card.id];
        return (
          <button
            key={card.id}
            type="button"
            className="review-status-card"
            data-tone={card.tone}
            aria-pressed={active === card.id}
            aria-label={`${card.label}: ${count}`}
            onClick={() => onSelect(card.id)}
          >
            <span className="review-status-icon">
              <ReviewIcon kind={card.id} />
            </span>
            <span className="review-status-text">
              <span className="review-status-label">{card.label}</span>
              <span className="review-status-count">{count.toLocaleString("en-US")}</span>
              <span className="review-status-unit">{count === 1 ? "sequence" : "sequences"}</span>
            </span>
          </button>
        );
      })}
    </nav>
  );
}
