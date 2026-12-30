import { useState, type FormEvent } from "react";

interface AskUserCardProps {
  question: string;
  options: string[];
  answered?: boolean;
  answer?: string;
  onAnswer: (answer: string) => void;
}

export function AskUserCard({
  question,
  options,
  answered = false,
  answer,
  onAnswer,
}: AskUserCardProps) {
  const [done, setDone] = useState(answered);
  const [draft, setDraft] = useState("");
  const [chosen, setChosen] = useState<string | null>(answer ?? null);
  const isDone = done || answered;
  const shownAnswer = chosen ?? answer ?? null;

  const answerWith = (value: string) => {
    const trimmed = value.trim();
    if (isDone || trimmed.length === 0) return;
    setDone(true);
    setChosen(trimmed);
    setDraft("");
    onAnswer(trimmed);
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    answerWith(draft);
  };

  return (
    <section className="ask-card" aria-label="Question from Cortex">
      <header className="card-head">
        <span className="badge">ask_user</span>
        <span>{question}</span>
      </header>
      <div className="card-actions">
        {options.map((option) => (
          <button
            key={option}
            type="button"
            className="btn"
            disabled={isDone}
            onClick={() => answerWith(option)}
          >
            {option}
          </button>
        ))}
      </div>
      <form className="ask-form" onSubmit={submit}>
        <label htmlFor="ask-free-text" className="caption">
          Answer
        </label>
        <input
          id="ask-free-text"
          className="input"
          value={draft}
          disabled={isDone}
          placeholder="Or type your own answer…"
          onChange={(event) => setDraft(event.target.value)}
        />
        <button type="submit" className="btn btn-primary" disabled={isDone}>
          Send answer
        </button>
      </form>
      {isDone ? (
        <p className="card-body muted">Answered: {shownAnswer ?? "yes"}</p>
      ) : (
        <p className="card-body muted caption">
          Options are chips; the composer stays usable for a free-text answer.
        </p>
      )}
    </section>
  );
}
