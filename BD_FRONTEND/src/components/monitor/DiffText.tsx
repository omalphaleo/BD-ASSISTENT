/**
 * Inline word diff of one email section: additions green, deletions red with a strikethrough.
 *
 * Needed so an admin reviewing a paused campaign sees exactly which words changed against the
 * pre-pause text and which stayed (T-253). Text is rendered as React text nodes, never as HTML,
 * so email content cannot inject markup. Colour is paired with a "+" or "-" screen-reader label
 * so the change is not conveyed by colour alone.
 */
import { diffWords } from "@/lib/monitor/diff";

type Props = Readonly<{ before: string; after: string }>;

export default function DiffText({ before, after }: Props) {
  const segments = diffWords(before, after);
  return (
    <p className="pause-diff">
      {segments.map((segment, index) => {
        if (segment.kind === "add") {
          return (
            <ins key={index} className="pause-diff-add">
              <span className="visually-hidden">[added: </span>
              {segment.text}
              <span className="visually-hidden">]</span>
            </ins>
          );
        }
        if (segment.kind === "del") {
          return (
            <del key={index} className="pause-diff-del">
              <span className="visually-hidden">[removed: </span>
              {segment.text}
              <span className="visually-hidden">]</span>
            </del>
          );
        }
        return <span key={index}>{segment.text}</span>;
      })}
    </p>
  );
}
