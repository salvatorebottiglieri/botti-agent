export type ConsoleRoute =
  | { name: "conversation" }
  | { name: "debug"; threadId?: string; runId?: string }
  | { name: "voice" };

function normalise(pathname: string): string {
  if (!pathname) return "/console";
  const withoutQuery = pathname.split("?")[0];
  if (withoutQuery.length > 1 && withoutQuery.endsWith("/")) {
    return withoutQuery.slice(0, -1);
  }
  return withoutQuery;
}

export function parseRoute(pathname: string, search: string): ConsoleRoute {
  const rawPath = pathname || "/console";
  const queryAt = rawPath.indexOf("?");
  const embeddedSearch = queryAt >= 0 ? rawPath.slice(queryAt) : "";
  const pathOnly = queryAt >= 0 ? rawPath.slice(0, queryAt) : rawPath;
  const path = normalise(pathOnly);
  const effectiveSearch = search || embeddedSearch;
  const params = new URLSearchParams(
    effectiveSearch.startsWith("?") ? effectiveSearch.slice(1) : effectiveSearch,
  );
  if (path === "/console/voice" || path === "/console/voice/") {
    return { name: "voice" };
  }
  if (path === "/console/debug") {
    const runId = params.get("run");
    return runId ? { name: "debug", runId } : { name: "debug" };
  }
  if (path.startsWith("/console/debug/threads/")) {
    const rest = path.slice("/console/debug/threads/".length);
    const segment = rest.split("/")[0] ?? "";
    if (segment.length > 0) {
      let threadId = segment;
      try {
        threadId = decodeURIComponent(segment);
      } catch {
        threadId = segment;
      }
      const runId = params.get("run");
      return runId
        ? { name: "debug", threadId, runId }
        : { name: "debug", threadId };
    }
    return { name: "debug" };
  }
  if (path === "/console/debug/" || path.startsWith("/console/debug/")) {
    return { name: "debug" };
  }
  if (path === "/console" || path === "/console/" || path === "") {
    return { name: "conversation" };
  }
  return { name: "conversation" };
}

export function routePath(
  route: ConsoleRoute,
  options: { runId?: string } = {},
): string {
  if (route.name === "voice") return "/console/voice";
  if (route.name === "debug") {
    const threadId = route.threadId;
    const runId = options.runId ?? route.runId;
    if (threadId) {
      const base = `/console/debug/threads/${encodeURIComponent(threadId)}`;
      return runId ? `${base}?run=${encodeURIComponent(runId)}` : base;
    }
    return "/console/debug";
  }
  return "/console";
}
