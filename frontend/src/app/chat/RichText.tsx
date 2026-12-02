import { parseRichText } from "@/lib/richText";

// Draws an assistant message: clickable links, bold text and bullets, nothing else.
// Everything is drawn as React text (never as HTML), so message content cannot inject markup.
export default function RichText({ text }: { text: string }) {
  return (
    <>
      {parseRichText(text).map((piece, index) => {
        if (piece.kind === "link") {
          const link = (
            <a href={piece.href} target="_blank" rel="noopener noreferrer nofollow">
              {piece.text}
            </a>
          );
          return piece.bold ? <strong key={index}>{link}</strong> : <span key={index}>{link}</span>;
        }
        if (piece.kind === "bold") {
          return <strong key={index}>{piece.text}</strong>;
        }
        return piece.text;
      })}
    </>
  );
}
