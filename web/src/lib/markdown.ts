export type MarkdownBlock =
  | { type: "paragraph"; text: string }
  | { type: "heading"; level: 1 | 2 | 3; text: string }
  | { type: "list"; ordered: boolean; items: string[] }
  | { type: "quote"; text: string }
  | { type: "code"; language: string; code: string };

export type InlineNode =
  | { type: "text"; text: string }
  | { type: "code"; text: string }
  | { type: "strong"; children: InlineNode[] }
  | { type: "em"; children: InlineNode[] }
  | { type: "link"; label: string; href: string };

export function safeLinkTarget(raw: string): string | null {
  const candidate = raw.trim();
  if (candidate.length === 0) return null;
  try {
    const parsed = new URL(candidate);
    if (
      parsed.protocol === "http:" ||
      parsed.protocol === "https:" ||
      parsed.protocol === "mailto:"
    ) {
      return candidate;
    }
  } catch {
    return null;
  }
  return null;
}

function findClosingParen(source: string, start: number): number {
  let depth = 1;
  for (let index = start; index < source.length; index += 1) {
    if (source[index] === "(") depth += 1;
    else if (source[index] === ")") {
      depth -= 1;
      if (depth === 0) return index;
    }
  }
  return -1;
}

export function parseInline(source: string): InlineNode[] {
  const nodes: InlineNode[] = [];
  let text = "";
  const flush = () => {
    if (text.length > 0) {
      nodes.push({ type: "text", text });
      text = "";
    }
  };
  let index = 0;
  while (index < source.length) {
    const char = source[index];
    if (char === "`") {
      const close = source.indexOf("`", index + 1);
      if (
        close > index + 1 &&
        !source.slice(index + 1, close).includes("\n")
      ) {
        flush();
        nodes.push({ type: "code", text: source.slice(index + 1, close) });
        index = close + 1;
        continue;
      }
      text += char;
      index += 1;
      continue;
    }
    if (char === "[") {
      const labelEnd = source.indexOf("]", index + 1);
      if (
        labelEnd > index + 1 &&
        source[labelEnd + 1] === "("
      ) {
        const end = findClosingParen(source, labelEnd + 2);
        if (end !== -1) {
          const label = source.slice(index + 1, labelEnd);
          const href = safeLinkTarget(source.slice(labelEnd + 2, end));
          flush();
          if (href !== null) {
            nodes.push({ type: "link", label, href });
          } else {
            nodes.push({ type: "text", text: label });
          }
          index = end + 1;
          continue;
        }
      }
      text += char;
      index += 1;
      continue;
    }
    if (char === "*") {
      const strong = source[index + 1] === "*";
      const marker = strong ? "**" : "*";
      const start = index + marker.length;
      const close = source.indexOf(marker, start);
      const inner = close > start ? source.slice(start, close) : null;
      if (inner !== null && !inner.includes("\n")) {
        flush();
        nodes.push({
          type: strong ? "strong" : "em",
          children: parseInline(inner),
        });
        index = close + marker.length;
        continue;
      }
      text += marker;
      index += marker.length;
      continue;
    }
    text += char;
    index += 1;
  }
  flush();
  return nodes;
}

function listItem(line: string): { ordered: boolean; text: string } | null {
  const unordered = /^\s{0,3}[-*]\s+(.*)$/.exec(line);
  if (unordered) return { ordered: false, text: unordered[1] };
  const ordered = /^\s{0,3}\d+\.\s+(.*)$/.exec(line);
  if (ordered) return { ordered: true, text: ordered[1] };
  return null;
}

export function parseMarkdown(source: string): MarkdownBlock[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: MarkdownBlock[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (line.trim().length === 0) {
      index += 1;
      continue;
    }
    if (/^\s{0,3}```/.test(line)) {
      const language = line.trim().slice(3).trim();
      const codeLines: string[] = [];
      index += 1;
      while (index < lines.length && !/^\s{0,3}```/.test(lines[index])) {
        codeLines.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      blocks.push({ type: "code", language, code: codeLines.join("\n") });
      continue;
    }
    const heading = /^\s{0,3}(#{1,3})\s+(.*)$/.exec(line);
    if (heading) {
      const level = Math.min(3, heading[1].length) as 1 | 2 | 3;
      blocks.push({ type: "heading", level, text: heading[2].trim() });
      index += 1;
      continue;
    }
    if (/^\s{0,3}>\s?/.test(line)) {
      const quoted: string[] = [];
      while (index < lines.length && /^\s{0,3}>\s?/.test(lines[index])) {
        quoted.push(lines[index].replace(/^\s{0,3}>\s?/, ""));
        index += 1;
      }
      blocks.push({ type: "quote", text: quoted.join("\n") });
      continue;
    }
    const first = listItem(line);
    if (first) {
      const items: string[] = [];
      let ordered = first.ordered;
      while (index < lines.length) {
        const item = listItem(lines[index]);
        if (!item) break;
        if (items.length === 0) ordered = item.ordered;
        items.push(item.text);
        index += 1;
      }
      blocks.push({ type: "list", ordered, items });
      continue;
    }
    const paragraph: string[] = [];
    while (
      index < lines.length &&
      lines[index].trim().length > 0 &&
      !/^\s{0,3}(```|#{1,3}\s|>|\d+\.\s|[-*]\s)/.test(lines[index])
    ) {
      paragraph.push(lines[index]);
      index += 1;
    }
    if (paragraph.length === 0) {
      paragraph.push(line);
      index += 1;
    }
    blocks.push({ type: "paragraph", text: paragraph.join("\n") });
  }
  return blocks;
}
