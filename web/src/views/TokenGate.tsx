import { useState, type FormEvent } from "react";
import { clearToken, writeToken } from "../auth/token";

interface TokenGateProps {
  error?: string | null;
  onConnect: (token: string) => void;
  onForget?: () => void;
}

export function TokenGate({ error, onConnect, onForget }: TokenGateProps) {
  const [value, setValue] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = value.trim();
    if (trimmed.length === 0) {
      setLocalError("Enter an API token to connect.");
      return;
    }
    setLocalError(null);
    writeToken(trimmed);
    onConnect(trimmed);
  };

  const forget = () => {
    clearToken();
    setValue("");
    setLocalError(null);
    onForget?.();
  };

  const message = localError ?? error ?? null;

  return (
    <section className="gate-card" aria-labelledby="gate-title">
      <div className="part-meta">
        <span className="rail-logo" aria-hidden="true">
          C
        </span>
        <span className="brand">
          Cortex <b>console</b>
        </span>
      </div>
      <h1 id="gate-title">Connect to your Cortex</h1>
      <p>
        Enter the API token you created with{" "}
        <span className="mono">uv run cortex token:create &lt;name&gt;</span>. It
        stays in this browser under{" "}
        <span className="mono">cortex.console.token</span>.
      </p>
      {message ? (
        <div className="banner banner-bad" role="alert">
          {message}
        </div>
      ) : null}
      <form onSubmit={submit} className="gate-form">
        <label htmlFor="console-token">API token</label>
        <input
          id="console-token"
          name="token"
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder="ctx_••••••••••••••••••••••••"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          className="input mono"
        />
        <div className="card-actions">
          <button type="submit" className="btn btn-primary">
            Connect
          </button>
          <button type="button" className="btn" onClick={forget}>
            Forget token
          </button>
        </div>
      </form>
      <p className="caption">
        No credential is sent until Connect. A rejected token shows an explicit
        error and keeps the loaded conversation until you reconnect.
      </p>
    </section>
  );
}
