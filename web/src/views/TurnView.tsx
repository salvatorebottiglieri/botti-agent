import type { TurnState } from "../state/turn";
import { AskUserCard } from "./AskUserCard";
import { ConsentCard } from "./ConsentCard";
import { ErrorPart } from "./ErrorPart";
import { MarkdownText } from "./MarkdownText";
import { ToolCard } from "./ToolCard";

interface TurnViewProps {
  turn: TurnState;
  onAnswerConsent?: (partId: string, label: string) => void;
  onAnswerAsk?: (partId: string, answer: string) => void;
  onRetry?: () => void;
}

export function TurnView({
  turn,
  onAnswerConsent,
  onAnswerAsk,
  onRetry,
}: TurnViewProps) {
  return (
    <div className="turn-parts">
      {turn.parts.map((part) => {
        switch (part.kind) {
          case "reasoning":
            return (
              <section
                key={part.id}
                className="reasoning"
                aria-label="Reasoning"
              >
                <span className="badge">thinking</span>
                <p className="reasoning-text">{part.text}</p>
              </section>
            );
          case "text":
            return (
              <div
                key={part.id}
                className={`text-part${part.streaming ? " streaming" : " settled"}`}
                data-streaming={part.streaming ? "true" : "false"}
              >
                <MarkdownText text={part.text} streaming={part.streaming} />
              </div>
            );
          case "tool":
            return (
              <ToolCard
                key={part.id}
                toolName={part.toolName}
                status={part.status}
                durationMs={part.durationMs}
                output={part.output}
                error={part.error}
              />
            );
          case "ask_user":
            return (
              <AskUserCard
                key={part.id}
                question={part.question}
                options={part.options}
                answered={part.answered}
                answer={part.answer}
                onAnswer={(answer) => onAnswerAsk?.(part.id, answer)}
              />
            );
          case "consent":
            return (
              <ConsentCard
                key={part.id}
                toolName={part.toolName}
                question={part.question}
                answered={part.answeredLabel}
                onAnswer={(label) => onAnswerConsent?.(part.id, label)}
              />
            );
          case "error":
            return (
              <ErrorPart
                key={part.id}
                message={part.message}
                code={part.code ?? undefined}
                retryable={part.retryable}
                onRetry={onRetry}
              />
            );
        }
      })}
    </div>
  );
}
