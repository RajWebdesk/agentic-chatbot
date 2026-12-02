// Turns an assistant message into safe pieces to draw: plain text, **bold**, and links.
//
// The assistant writes simple Markdown such as "[View The Complete Snowboard](https://...)" and
// "**Price** $600". This understands ONLY that: links, bold, and "* " / "- " list markers. It never
// produces HTML: the result is data that React draws as text, so a message cannot inject markup or
// scripts. Only http and https addresses become links ("javascript:" and the like stay plain text).

export type Piece =
  | { kind: "text"; text: string }
  | { kind: "bold"; text: string }
  | { kind: "link"; text: string; href: string; bold?: boolean };

// 1 = link label, 2 = link address, 3 = bold text, 4 = a bare web address
const TOKEN =
  /\[([^\]\n]{1,200})\]\((https?:\/\/[^\s)]{1,2000})\)|\*\*([^*\n]{1,200})\*\*|(https?:\/\/[^\s<>()[\]]{1,2000})/g;

// A bare address often ends a sentence: "see https://shop.test/a." must not link the full stop.
const TRAILING_PUNCTUATION = /[.,;:!?]+$/;

function isSafeHttpUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:";
  } catch {
    return false;
  }
}

function push(pieces: Piece[], piece: Piece) {
  const last = pieces[pieces.length - 1];
  if (piece.kind === "text" && piece.text === "") return;
  if (piece.kind === "text" && last?.kind === "text") {
    last.text += piece.text; // keep neighbouring plain text as one piece
  } else {
    pieces.push(piece);
  }
}

export function parseRichText(input: string): Piece[] {
  // "* item" and "- item" at the start of a line become a bullet; nothing else about lists changes.
  return parseInline(input.replace(/^[ \t]*[*-][ \t]+/gm, "• "));
}

function parseInline(text: string): Piece[] {
  const pieces: Piece[] = [];
  let cursor = 0;
  for (const match of text.matchAll(TOKEN)) {
    const start = match.index ?? 0;
    push(pieces, { kind: "text", text: text.slice(cursor, start) });
    cursor = start + match[0].length;

    const [whole, label, address, bold, bare] = match;
    if (label !== undefined && address !== undefined) {
      if (isSafeHttpUrl(address)) {
        push(pieces, { kind: "link", text: label, href: address });
      } else {
        push(pieces, { kind: "text", text: whole });
      }
    } else if (bold !== undefined) {
      // Bold text may hold a link, as in "**[View product](https://...)**": look inside it.
      for (const inner of parseInline(bold)) {
        if (inner.kind === "link") push(pieces, { ...inner, bold: true });
        else if (inner.kind === "text") push(pieces, { kind: "bold", text: inner.text });
        else push(pieces, inner);
      }
    } else if (bare !== undefined) {
      const trailing = TRAILING_PUNCTUATION.exec(bare)?.[0] ?? "";
      const address2 = trailing ? bare.slice(0, -trailing.length) : bare;
      if (isSafeHttpUrl(address2)) {
        push(pieces, { kind: "link", text: address2, href: address2 });
        push(pieces, { kind: "text", text: trailing });
      } else {
        push(pieces, { kind: "text", text: whole });
      }
    }
  }
  push(pieces, { kind: "text", text: text.slice(cursor) });
  return pieces;
}
