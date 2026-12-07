export type Segment = { text: string; code: boolean };

export type InlinePart =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "cite"; claimIds: string[] };

const CLAIM_GROUP_RE = /\s*\[((?:f:[^\s,\]]+#\d+(?:\s*,\s*)?)+)\]/g;
const CLAIM_ID_RE = /f:[^\s,\]]+#\d+/g;

/** Split a sentence on `backtick` spans so commands can render as code. */
export function splitCode(sentence: string): Segment[] {
  return sentence.split(/`+([^`]+)`+/).flatMap((text, i) => text ? [{ text, code: i % 2 === 1 }] : []);
}

/** Parse inline backtick code spans and `[f:...#n]` claim markers for clean display. */
export function parseInline(sentence: string): InlinePart[] {
  const parts: InlinePart[] = [];
  let cursor = 0;
  CLAIM_GROUP_RE.lastIndex = 0;
  for (const match of sentence.matchAll(CLAIM_GROUP_RE)) {
    const start = match.index ?? 0;
    if (start > cursor) {
      for (const seg of splitCode(sentence.slice(cursor, start))) {
        parts.push({ kind: seg.code ? "code" : "text", text: seg.text });
      }
    }
    const claimIds = match[1].match(CLAIM_ID_RE) ?? [];
    if (claimIds.length) parts.push({ kind: "cite", claimIds });
    cursor = start + match[0].length;
  }
  if (cursor < sentence.length) {
    for (const seg of splitCode(sentence.slice(cursor))) {
      parts.push({ kind: seg.code ? "code" : "text", text: seg.text });
    }
  }
  return parts;
}
