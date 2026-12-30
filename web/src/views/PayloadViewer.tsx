import { useState } from "react";

export interface PayloadViewerProps {
  payload: Record<string, unknown>;
  label?: string;
}

export function PayloadViewer({ payload, label }: PayloadViewerProps) {
  const text = JSON.stringify(payload ?? {}, null, 2);
  const [copied, setCopied] = useState(false);

  const copy = () => {
    const clipboard =
      typeof navigator === "undefined" ? undefined : navigator.clipboard;
    if (!clipboard || typeof clipboard.writeText !== "function") return;
    try {
      void clipboard.writeText(text).then(
        () => setCopied(true),
        () => setCopied(false),
      );
    } catch {
      setCopied(false);
    }
  };

  return (
    <details className="payload-viewer">
      <summary>Raw JSON</summary>
      {label ? <span className="caption">{label}</span> : null}
      <pre className="json">{text}</pre>
      <button type="button" className="btn btn-small" onClick={copy}>
        {copied ? "Copied" : "Copy"}
      </button>
    </details>
  );
}
