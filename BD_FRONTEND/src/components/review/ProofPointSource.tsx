/**
 * Read-only "Proof point source" block under a drafted email (T-622, Stage 3b).
 *
 * Needed so the reviewer can see which approved knowledge item the draft's proof point came from
 * (T-618 stores the ids; the review answer carries title and source name). Used by `EmailCard`
 * for the first email. Everything is rendered as plain text; the item's body is never shown.
 */
import type { UsedKnowledgeItem } from "@/lib/review/api";

/** Shows the used items (title, then "From: source"), or a neutral line when none were used. */
export default function ProofPointSource({
  items,
}: Readonly<{ items: readonly UsedKnowledgeItem[] | null | undefined }>) {
  // A missing field is treated as "none used" and never breaks the screen.
  const used = items ?? [];
  return (
    <section className="review-proof-source" aria-label="Proof point source">
      <h4 className="review-proof-source-title">Proof point source</h4>
      {used.length === 0 ? (
        <p className="review-proof-source-empty">No proof point used in this email.</p>
      ) : (
        <ul className="review-proof-source-list">
          {used.map((item) => (
            <li key={item.id} className="review-proof-source-item">
              {/* Plain text on purpose: React escapes it, so a title can never run as HTML. */}
              <span className="review-proof-source-name">{item.title}</span>
              {item.source_name && (
                <span className="review-proof-source-from">From: {item.source_name}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
