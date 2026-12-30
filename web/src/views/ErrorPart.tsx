interface ErrorPartProps {
  message: string;
  code?: string;
  retryable?: boolean;
  onRetry?: () => void;
}

export function ErrorPart({
  message,
  code,
  retryable = true,
  onRetry,
}: ErrorPartProps) {
  return (
    <section className="error-card" role="alert" aria-label="Turn error">
      <header className="card-head">
        <span className="bad-text">
          error{code ? ` · ${code}` : ""}
        </span>
      </header>
      <p className="card-body">{message}</p>
      {retryable && onRetry ? (
        <div className="card-actions">
          <button type="button" className="btn btn-danger" onClick={onRetry}>
            Retry
          </button>
        </div>
      ) : null}
    </section>
  );
}
