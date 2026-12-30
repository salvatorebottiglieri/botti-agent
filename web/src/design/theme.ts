export const THEME_KEY = "cortex.console.theme";

export type Theme = "dark" | "light";

function storage(): Storage | null {
  try {
    return typeof globalThis.localStorage !== "undefined"
      ? globalThis.localStorage
      : null;
  } catch {
    return null;
  }
}

export function readTheme(): Theme {
  const store = storage();
  if (!store) return "dark";
  const stored = store.getItem(THEME_KEY);
  return stored === "light" ? "light" : "dark";
}

export function writeTheme(theme: Theme): void {
  const store = storage();
  if (!store) return;
  store.setItem(THEME_KEY, theme);
}

export function applyTheme(theme: Theme): void {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = theme;
}
