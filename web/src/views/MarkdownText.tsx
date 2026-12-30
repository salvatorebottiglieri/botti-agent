import { Fragment, useState, type ReactNode } from "react";
import {
  parseInline,
  parseMarkdown,
  type InlineNode,
  type MarkdownBlock,
} from "../lib/markdown";

function renderInline(nodes: InlineNode[], keyPrefix: string): ReactNode[] {
  return nodes.map((node, index) => {
    const key = `${keyPrefix}:${index}`;
    switch (node.type) {
      case "text":
        return <Fragment key={key}>{node.text}</Fragment>;
      case "code":
        return (
          <code key={key} className="md-code-inline">
            {node.text}
          </code>
        );
      case "strong":
        return (
          <strong key={key}>{renderInline(node.children, `${key}:s`)}</strong>
        );
      case "em":
        return <em key={key}>{renderInline(node.children, `${key}:e`)}</em>;
      case "link":
        return (
          <a
            key={key}
            href={node.href}
            target="_blank"
            rel="noreferrer noopener"
          >
            {node.label}
          </a>
        );
    }
  });
}

function renderLines(text: string, keyPrefix: string): ReactNode[] {
  const lines = text.split("\n");
  const nodes: ReactNode[] = [];
  lines.forEach((line, index) => {
    if (index > 0) {
      nodes.push(<br key={`${keyPrefix}:br:${index}`} />);
    }
    nodes.push(
      <Fragment key={`${keyPrefix}:line:${index}`}>
        {renderInline(parseInline(line), `${keyPrefix}:${index}`)}
      </Fragment>,
    );
  });
  return nodes;
}

function CodeBlock({
  language,
  code,
  keyPrefix,
}: {
  language: string;
  code: string;
  keyPrefix: string;
}) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    const fallback = (): boolean => {
      if (typeof document === "undefined") return false;
      try {
        const area = document.createElement("textarea");
        area.value = code;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        const ok = typeof document.execCommand === "function" && document.execCommand("copy");
        document.body.removeChild(area);
        return ok;
      } catch {
        return false;
      }
    };
    setCopied(true);
    if (typeof window !== "undefined") {
      window.setTimeout(() => setCopied(false), 2000);
    }
    try {
      const clipboard =
        typeof navigator !== "undefined" ? navigator.clipboard : undefined;
      if (clipboard && typeof clipboard.writeText === "function") {
        void Promise.resolve(clipboard.writeText(code)).catch(() => {
          fallback();
        });
      } else {
        fallback();
      }
    } catch {
      fallback();
    }
  };
  return (
    <div className="md-code" data-key={keyPrefix}>
      <div className="md-code-head">
        {language.length > 0 ? (
          <span className="md-code-lang mono">{language}</span>
        ) : (
          <span className="md-code-lang mono">code</span>
        )}
        <button
          type="button"
          className="btn btn-small"
          onClick={copy}
        >
          {copied ? "Copied" : "Copy code"}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

function Block({ block, index }: { block: MarkdownBlock; index: number }) {
  const keyPrefix = `md:${index}`;
  switch (block.type) {
    case "heading": {
      const content = renderInline(
        parseInline(block.text),
        `${keyPrefix}:h`,
      );
      if (block.level === 1) return <h1>{content}</h1>;
      if (block.level === 2) return <h2>{content}</h2>;
      return <h3>{content}</h3>;
    }
    case "paragraph":
      return <p>{renderLines(block.text, `${keyPrefix}:p`)}</p>;
    case "quote":
      return <blockquote>{renderLines(block.text, `${keyPrefix}:q`)}</blockquote>;
    case "list":
      if (block.ordered) {
        return (
          <ol>
            {block.items.map((item, itemIndex) => (
              <li key={`${keyPrefix}:li:${itemIndex}`}>
                {renderInline(parseInline(item), `${keyPrefix}:${itemIndex}`)}
              </li>
            ))}
          </ol>
        );
      }
      return (
        <ul>
          {block.items.map((item, itemIndex) => (
            <li key={`${keyPrefix}:li:${itemIndex}`}>
              {renderInline(parseInline(item), `${keyPrefix}:${itemIndex}`)}
            </li>
          ))}
        </ul>
      );
    case "code":
      return (
        <CodeBlock
          language={block.language}
          code={block.code}
          keyPrefix={keyPrefix}
        />
      );
  }
}

export function MarkdownText({
  text,
  streaming = false,
}: {
  text: string;
  streaming?: boolean;
}) {
  const blocks = parseMarkdown(text);
  return (
    <div
      className={`markdown-text${streaming ? " streaming" : ""}`}
      data-streaming={streaming ? "true" : "false"}
    >
      {blocks.map((block, index) => (
        <Block key={`md:${index}`} block={block} index={index} />
      ))}
      {streaming ? (
        <span className="streaming-caret" aria-hidden="true" />
      ) : null}
    </div>
  );
}
