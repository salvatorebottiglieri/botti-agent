import { useCallback, useEffect, useMemo, useState } from "react";
import { createClient, UnauthorizedError } from "./api/client";
import { clearToken, readToken } from "./auth/token";
import { applyTheme, readTheme, writeTheme, type Theme } from "./design/theme";
import { parseRoute, type ConsoleRoute } from "./lib/routes";
import { ConversationView } from "./views/ConversationView";
import { DebugPanel } from "./views/DebugPanel";
import { Shell } from "./views/Shell";
import { TokenGate } from "./views/TokenGate";
import { VoicePlaceholder } from "./views/VoicePlaceholder";

function initialRoute(): ConsoleRoute {
  if (typeof window === "undefined") return { name: "conversation" };
  return parseRoute(window.location.pathname, window.location.search);
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => readToken());
  const [generation, setGeneration] = useState(0);
  const [unauthorized, setUnauthorized] = useState(false);
  const [gateError, setGateError] = useState<string | null>(null);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const [route, setRoute] = useState<ConsoleRoute>(initialRoute);
  const [agentStatus, setAgentStatus] = useState("ready");

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    const onPop = () => {
      setRoute(parseRoute(window.location.pathname, window.location.search));
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const client = useMemo(
    () => (token ? createClient(token) : null),
    [generation, token],
  );

  const navigate = useCallback((path: string) => {
    if (typeof window !== "undefined") {
      window.history.pushState({}, "", path);
      setRoute(parseRoute(window.location.pathname, window.location.search));
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme((current) => {
      const next: Theme = current === "dark" ? "light" : "dark";
      writeTheme(next);
      applyTheme(next);
      return next;
    });
  }, []);

  const handleUnauthorized = useCallback(() => {
    setUnauthorized(true);
    setGateError(
      "401 unauthorized — invalid API token. The loaded conversation is kept locally until you reconnect or clear it.",
    );
  }, []);

  const handleConnect = useCallback(() => {
    const stored = readToken();
    if (!stored) {
      setGateError("Could not read the saved token. Enter it again.");
      return;
    }
    setToken(stored);
    setGeneration((value) => value + 1);
    setUnauthorized(false);
    setGateError(null);
    setAgentStatus("ready");
  }, []);

  const handleForget = useCallback(() => {
    clearToken();
    setToken(null);
    setUnauthorized(false);
    setGateError(null);
  }, []);

  if (!token || !client) {
    return (
      <div className="gate-screen">
        <TokenGate onConnect={handleConnect} onForget={handleForget} />
      </div>
    );
  }

  const debugRoute = route.name === "debug" ? route : null;

  return (
    <div className="console-root">
      <Shell
        client={client}
        route={route}
        theme={theme}
        status={agentStatus}
        onNavigate={navigate}
        onToggleTheme={toggleTheme}
        onForgetToken={handleForget}
        onUnauthorized={handleUnauthorized}
      >
        {route.name === "conversation" ? (
          <ConversationView
            client={client}
            onUnauthorized={handleUnauthorized}
            onStatusChange={setAgentStatus}
          />
        ) : null}
        {debugRoute ? (
          <DebugPanel
            client={client}
            threadId={debugRoute.threadId}
            runId={debugRoute.runId}
            onSelectThread={(threadId) =>
              navigate(`/console/debug/threads/${encodeURIComponent(threadId)}`)
            }
            onSelectRun={(threadId, runId) =>
              navigate(
                `/console/debug/threads/${encodeURIComponent(threadId)}?run=${encodeURIComponent(runId)}`,
              )
            }
            onUnauthorized={handleUnauthorized}
          />
        ) : null}
        {route.name === "voice" ? <VoicePlaceholder /> : null}
      </Shell>
      {unauthorized ? (
        <div className="gate-overlay">
          <TokenGate
            error={gateError}
            onConnect={handleConnect}
            onForget={handleForget}
          />
        </div>
      ) : null}
    </div>
  );
}

export function isUnauthorized(error: unknown): boolean {
  return error instanceof UnauthorizedError;
}
