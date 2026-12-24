"use client";

import { useState } from "react";
import { API_URL } from "../../../../lib/api";

// The one tag a business pastes into its website to get the chat widget (plan task 8.9). It holds only the PUBLIC widget
// id; the widget works only from the websites listed above, so showing it to every member is safe.
export default function WidgetSnippet({ widgetId }: { widgetId: string }) {
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  const snippet = `<script src="${window.location.origin}/widget.js" data-widget-id="${widgetId}" data-api-url="${API_URL}" defer></script>`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(snippet);
      setCopied("yes");
    } catch {
      setCopied("no");
    }
  }

  return (
    <>
      <p>
        Paste this tag just before the closing <code>&lt;/body&gt;</code> of every page where the chat should appear. The
        website must be in the allowed list above, or the chat will say it is not available there.
      </p>
      <textarea
        readOnly
        value={snippet}
        rows={3}
        aria-label="Installation snippet"
        className="snippet"
        onFocus={(event) => event.currentTarget.select()}
      />
      <div className="actions">
        <button className="btn-primary" onClick={() => void copy()}>
          Copy snippet
        </button>
        {copied === "yes" && <span role="status">Copied.</span>}
        {copied === "no" && <span role="status">Could not copy: select the text above and copy it by hand.</span>}
      </div>
      <p>
        <small>
          The chat title and greeting come from Settings. Optional on the same tag: <code>data-color</code> (like #1a56db), and{" "}
          <code>data-title</code> or <code>data-greeting</code> to override Settings. In production, the script and API addresses above must be the public https addresses.
        </small>
      </p>
    </>
  );
}
