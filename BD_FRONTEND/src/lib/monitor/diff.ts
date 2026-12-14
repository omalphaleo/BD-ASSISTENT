/**
 * Word-level text diff for the pause review.
 *
 * Needed so the admin sees exactly which words a rep added or removed in an email section,
 * instead of two long texts to compare by eye (T-253). Pure presentation helper: it never
 * decides what may change, the server already stored the before and after.
 */

export type DiffKind = "same" | "add" | "del";

export type DiffSegment = Readonly<{ kind: DiffKind; text: string }>;

// Splits into words and the whitespace between them, so joining the segments restores the text.
const TOKEN_PATTERN = /\s+|[^\s]+/g;

function tokenize(text: string): string[] {
  return text.match(TOKEN_PATTERN) ?? [];
}

/**
 * Longest-common-subsequence diff over words. Equal runs are "same", words only in `before` are
 * "del" and words only in `after` are "add". Neighbouring segments of one kind are merged.
 */
export function diffWords(before: string, after: string): DiffSegment[] {
  const a = tokenize(before);
  const b = tokenize(after);
  // lcs[i][j] = length of the common subsequence of a[i..] and b[j..].
  const lcs: number[][] = Array.from({ length: a.length + 1 }, () =>
    new Array<number>(b.length + 1).fill(0),
  );
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i][j] =
        a[i] === b[j]
          ? lcs[i + 1][j + 1] + 1
          : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }

  const segments: DiffSegment[] = [];
  const push = (kind: DiffKind, text: string) => {
    const last = segments[segments.length - 1];
    if (last && last.kind === kind) {
      segments[segments.length - 1] = { kind, text: last.text + text };
    } else {
      segments.push({ kind, text });
    }
  };

  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push("same", a[i]);
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      push("del", a[i++]);
    } else {
      push("add", b[j++]);
    }
  }
  while (i < a.length) push("del", a[i++]);
  while (j < b.length) push("add", b[j++]);
  return segments;
}
