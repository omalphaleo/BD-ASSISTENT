/**
 * Display helpers for a reply's conversation: message order and splitting off quoted text.
 *
 * Needed because a real reply arrives with our whole email quoted under it, which buries the few
 * words the lead wrote. `ReplyThread` uses these to show the new text on its own. Display only:
 * the stored message and its classification are never changed, and no text is ever discarded.
 */

/** A message split into what the sender wrote and the quoted email under it (null: none found). */
export type SplitText = Readonly<{ text: string; quoted: string | null }>;

type Entry = Readonly<{ direction: string; occurred_at: string }>;

/** Outlook draws a line of underscores above the quoted email. */
const UNDERSCORE_LINE = /^\s*_{5,}\s*$/;
const ORIGINAL_MESSAGE_LINE = /^\s*-{2,}\s*original message\s*-{2,}\s*$/i;
/** Outlook header fields; the asterisks appear when bold HTML is turned into plain text. */
const FROM_FIELD = /^\s*\*?from:\*?\s/i;
const DATE_FIELD = /^\s*\*?(sent|date):\*?\s/i;
const ADDRESS_FIELD = /^\s*\*?(to|subject):\*?\s/i;
/** How many lines after "From:" may hold the rest of the header block. */
const HEADER_BLOCK_LINES = 5;
/** Gmail: "On <date>, <name> wrote:". The digit (from the date) avoids matching ordinary prose. */
const ON_WROTE = /^\s*on\s.*\d.*wrote:\s*$/i;
const QUOTED_LINE = /^\s*>/;

/** Oldest first; at the same instant our email comes before the reply it prompted. */
export function sortThread<T extends Entry>(entries: readonly T[]): T[] {
  const rank = (entry: T) => (entry.direction === "outbound" ? 0 : 1);
  return [...entries].sort(
    (a, b) => Date.parse(a.occurred_at) - Date.parse(b.occurred_at) || rank(a) - rank(b),
  );
}

/** True when the line starts an unprefixed quote: everything from here on is the old email. */
function startsOriginal(lines: readonly string[], index: number): boolean {
  const line = lines[index];
  if (UNDERSCORE_LINE.test(line) || ORIGINAL_MESSAGE_LINE.test(line)) return true;
  if (!FROM_FIELD.test(line)) return false;
  // "From:" alone can be ordinary writing, so a date and a recipient or subject must follow.
  const block = lines.slice(index + 1, index + 1 + HEADER_BLOCK_LINES);
  return block.some((next) => DATE_FIELD.test(next)) && block.some((next) => ADDRESS_FIELD.test(next));
}

/** How many lines the "On ... wrote:" header takes here (mail clients may wrap it); 0 if none. */
function onWroteLength(lines: readonly string[], index: number): number {
  if (ON_WROTE.test(lines[index])) return 1;
  const next = lines[index + 1];
  const wrapped = lines[index].trim() !== "" && next !== undefined;
  return wrapped && ON_WROTE.test(`${lines[index]} ${next}`) ? 2 : 0;
}

/**
 * Splits a reply into the new text and the quoted original (Outlook, Gmail, "Original Message"
 * and ">" lines). Answers written between or under ">" lines stay in the new text. When nothing
 * is quoted, or nothing new would be left, the whole message is returned as the text.
 */
export function splitQuotedText(body: string): SplitText {
  const lines = body.split(/\r?\n/);
  const own: string[] = [];
  const quoted: string[] = [];
  let index = 0;
  while (index < lines.length) {
    if (startsOriginal(lines, index)) {
      quoted.push(...lines.slice(index));
      break;
    }
    const header = onWroteLength(lines, index);
    if (header > 0) {
      const following = lines.slice(index + header).find((line) => line.trim() !== "");
      // Without ">" marks under the header there is no way to tell where the quote ends.
      if (following === undefined || !QUOTED_LINE.test(following)) {
        quoted.push(...lines.slice(index));
        break;
      }
      quoted.push(...lines.slice(index, index + header));
      index += header;
      continue;
    }
    (QUOTED_LINE.test(lines[index]) ? quoted : own).push(lines[index]);
    index += 1;
  }
  const text = own.join("\n").trim();
  const rest = quoted.join("\n").trim();
  return text && rest ? { text, quoted: rest } : { text: body, quoted: null };
}
