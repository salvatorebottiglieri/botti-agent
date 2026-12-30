import { useState } from "react";
import { CONSENT_OPTIONS } from "../lib/consent";

interface ConsentCardProps {
  toolName: string;
  question: string;
  answered?: string | null;
  onAnswer: (label: string) => void;
}

export function ConsentCard({
  toolName,
  question,
  answered = null,
  onAnswer,
}: ConsentCardProps) {
  const [localChosen, setLocalChosen] = useState<string | null>(null);
  const chosen = localChosen ?? answered;

  return (
    <section
      className={`consent-card${chosen ? " consent-answered" : ""}`}
      aria-label="Consent request"
    >
      <header className="card-head">
        <span className="badge">{chosen ? "consent answered" : "consent requested"}</span>
        <span className="mono">{toolName}</span>
      </header>
      <p className="card-body">{question}</p>
      <div className="card-actions">
        {CONSENT_OPTIONS.map((label) => (
          <button
            key={label}
            type="button"
            className={`btn${label === "deny" ? " btn-danger" : ""}${
              label === CONSENT_OPTIONS[0] && !chosen ? " btn-primary" : ""
            }`}
            disabled={chosen !== null}
            onClick={() => {
              if (chosen !== null) return;
              setLocalChosen(label);
              onAnswer(label);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {chosen ? (
        <p className="card-body muted">Answered: {chosen}</p>
      ) : (
        <p className="card-body muted caption">
          Labels are sent verbatim as the next message; nothing is auto-approved.
          The card freezes after one answer and stays in the conversation.
        </p>
      )}
    </section>
  );
}
