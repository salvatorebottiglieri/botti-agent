import { describe, expect, it } from "vitest";
import tokensCss from "./tokens.css?raw";
import { readTheme, THEME_KEY, writeTheme } from "./theme";

function parseDeclarations(block: string): Record<string, string> {
  const declarations: Record<string, string> = {};
  const pattern = /(--[\w-]+)\s*:\s*([^;]+);/g;
  let match = pattern.exec(block);
  while (match) {
    declarations[match[1]] = match[2].trim();
    match = pattern.exec(block);
  }
  return declarations;
}

function themeBlocks(): {
  dark: Record<string, string>;
  light: Record<string, string>;
} {
  const rootMatch = /:root\s*\{([^}]*)\}/.exec(tokensCss);
  const lightMatch = /\[data-theme=["']light["']\]\s*\{([^}]*)\}/.exec(tokensCss);
  if (!rootMatch || !lightMatch) throw new Error("tokens.css is missing a theme block");
  return {
    dark: parseDeclarations(rootMatch[1]),
    light: parseDeclarations(lightMatch[1]),
  };
}

function luminance(hex: string): number {
  const value = hex.replace("#", "");
  const channels = [0, 2, 4].map((index) => {
    const channel = parseInt(value.slice(index, index + 2), 16) / 255;
    return channel <= 0.03928
      ? channel / 12.92
      : Math.pow((channel + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function contrast(foreground: string, background: string): number {
  const first = luminance(foreground);
  const second = luminance(background);
  const lighter = Math.max(first, second);
  const darker = Math.min(first, second);
  return (lighter + 0.05) / (darker + 0.05);
}

describe("design tokens", () => {
  it("contrast both themes and reduced motion", () => {
    const blocks = themeBlocks();
    for (const [name, theme] of Object.entries(blocks)) {
      for (const background of ["--canvas", "--surface", "--raised"]) {
        for (const role of ["--text", "--text2", "--muted"]) {
          const ratio = contrast(theme[role], theme[background]);
          expect(ratio, `${name}: ${role} on ${background}`).toBeGreaterThanOrEqual(4.5);
        }
      }
      expect(contrast(theme["--text"], theme["--accent-soft"])).toBeGreaterThanOrEqual(4.5);
      expect(contrast(theme["--on-accent"], theme["--accent"])).toBeGreaterThanOrEqual(4.5);
    }

    expect(tokensCss).toContain("@media (prefers-reduced-motion: reduce)");
    const reduced = tokensCss.split("@media (prefers-reduced-motion: reduce)")[1] ?? "";
    expect(reduced).toContain("animation: none");
    expect(reduced).toContain("transition: none");

    writeTheme("light");
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
    expect(readTheme()).toBe("light");
    localStorage.removeItem(THEME_KEY);
    expect(readTheme()).toBe("dark");
    localStorage.setItem(THEME_KEY, "sepia");
    expect(readTheme()).toBe("dark");
  });
});
