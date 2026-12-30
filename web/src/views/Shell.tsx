import { useEffect, useRef, useState, type ReactNode } from "react";
import type { CortexClient } from "../api/client";
import { UnauthorizedError } from "../api/client";
import type { ConsoleRoute } from "../lib/routes";
import { VoiceSlot } from "./VoiceSlot";

interface ShellProps {
  client: CortexClient;
  route: ConsoleRoute;
  theme: "dark" | "light";
  status?: string;
  onNavigate: (path: string) => void;
  onToggleTheme: () => void;
  onForgetToken: () => void;
  onUnauthorized?: (error: UnauthorizedError) => void;
  children: ReactNode;
}

export function Shell({
  client,
  route,
  theme,
  status = "ready",
  onNavigate,
  onToggleTheme,
  onForgetToken,
  onUnauthorized,
  children,
}: ShellProps) {
  const [hiddenCount, setHiddenCount] = useState<number | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const unauthorizedRef = useRef(onUnauthorized);
  unauthorizedRef.current = onUnauthorized;

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "hidden"
      ) {
        return;
      }
      try {
        const page = await client.listThreads({ state: "active", limit: 20 });
        if (!cancelled) setHiddenCount(page.items.length);
      } catch (error) {
        if (!cancelled) setHiddenCount(null);
        if (error instanceof UnauthorizedError) {
          unauthorizedRef.current?.(error);
        }
        // Any other hidden-activity failure stays silent by design.
      }
    };
    void poll();
    const timer = setInterval(() => {
      void poll();
    }, 5000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [client]);

  const navigate = (path: string) => (event: React.MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    onNavigate(path);
  };

  const hiddenLabel =
    hiddenCount === null
      ? null
      : hiddenCount === 1
        ? "1 hidden thread active"
        : `${hiddenCount} hidden threads active`;

  return (
    <div className="app-shell">
      <nav className="rail" aria-label="Console sections">
        <div className="rail-logo" aria-hidden="true">
          C
        </div>
        <a
          href="/console"
          className={`rail-btn${route.name === "conversation" ? " active" : ""}`}
          aria-current={route.name === "conversation" ? "page" : undefined}
          onClick={navigate("/console")}
        >
          Chat
        </a>
        <a
          href="/console/debug"
          className={`rail-btn${route.name === "debug" ? " active" : ""}`}
          aria-current={route.name === "debug" ? "page" : undefined}
          onClick={navigate("/console/debug")}
        >
          Debug
        </a>
        <div className="rail-spacer" />
        <button
          type="button"
          className="rail-btn"
          onClick={onToggleTheme}
          aria-label={
            theme === "dark" ? "Switch to light theme" : "Switch to dark theme"
          }
        >
          Theme
        </button>
      </nav>
      <div className="col">
        <header className="topbar">
          <span className="brand">
            Cortex <b>console</b>
          </span>
          <span
            className="chip chip-accent"
            role="status"
            data-testid="agent-status"
          >
            <span className="dot" aria-hidden="true" />
            {status}
          </span>
          {hiddenLabel && hiddenCount !== null && hiddenCount > 0 ? (
            <span className="chip" data-testid="hidden-activity">
              <span className="dot" aria-hidden="true" />
              {hiddenLabel}
            </span>
          ) : null}
          <span className="spacer" />
          <VoiceSlot />
          <button
            type="button"
            className="btn"
            onClick={onToggleTheme}
            aria-label={
              theme === "dark" ? "Switch to light theme" : "Switch to dark theme"
            }
          >
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          <div className="token-menu">
            <button
              type="button"
              className="btn"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((open) => !open)}
            >
              Token ▾
            </button>
            {menuOpen ? (
              <div className="menu" role="menu" aria-label="Token menu">
                <p className="caption">Stored in this browser only.</p>
                <button
                  type="button"
                  role="menuitem"
                  className="btn"
                  onClick={() => {
                    setMenuOpen(false);
                    onForgetToken();
                  }}
                >
                  Forget token
                </button>
              </div>
            ) : null}
          </div>
        </header>
        <main className="main-pane">{children}</main>
      </div>
    </div>
  );
}
