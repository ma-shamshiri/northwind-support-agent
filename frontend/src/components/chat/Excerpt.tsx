import type { ReactNode } from "react";

import styles from "./Message.module.css";

/**
 * The cited text of a knowledge base section, which is markdown. Renders the few things
 * the documents use (headings, lists, tables, code, bold) as React elements; nothing
 * is ever inserted as HTML. The excerpt may be cut off anywhere.
 */
export function Excerpt({ text, section }: { text: string; section: string }) {
  return <blockquote className={styles.excerpt}>{blocks(text, section)}</blockquote>;
}

function inline(text: string): ReactNode[] {
  // Odd parts are what stood between a pair of double asterisks.
  const parts = text.split("**");
  if (parts.length % 2 === 0) {
    return [text];
  }
  return parts.map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

const ITEM = /^(-|\d+\.)\s+(.*)$/;
const HEADING = /^#{1,6}\s+(.*)$/;

function cells(row: string): string[] {
  return row
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((cell) => cell.trim());
}

function blocks(text: string, section: string): ReactNode[] {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  const take = (test: (line: string) => boolean) => {
    const taken: string[] = [];
    while (i < lines.length && test(lines[i] ?? "")) {
      taken.push(lines[i] ?? "");
      i++;
    }
    return taken;
  };
  while (i < lines.length) {
    const line = lines[i] ?? "";
    const key = out.length;
    const heading = HEADING.exec(line);
    if (!line.trim()) {
      i++;
    } else if (heading) {
      i++;
      // The section's own heading is already the source's title.
      if (heading[1] !== section) {
        out.push(
          <p key={key} className={styles.excerptHeading}>
            {inline(heading[1] ?? "")}
          </p>,
        );
      }
    } else if (line.startsWith("```")) {
      i++;
      const code = take((l) => !l.startsWith("```"));
      i++;
      out.push(<pre key={key}>{code.join("\n")}</pre>);
    } else if (line.startsWith("|")) {
      const rows = take((l) => l.startsWith("|")).filter((row) => !/^[|\s:-]+$/.test(row));
      const [head = "", ...body] = rows;
      out.push(
        <div key={key} className={styles.tableScroll} tabIndex={0} role="group" aria-label="Table">
          <table>
            <thead>
              <tr>
                {cells(head).map((cell, c) => (
                  <th key={c}>{inline(cell)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.map((row, r) => (
                <tr key={r}>
                  {cells(row).map((cell, c) => (
                    <td key={c}>{inline(cell)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
    } else if (ITEM.test(line)) {
      const ordered = !line.startsWith("-");
      const items: string[] = [];
      for (const part of take((l) => ITEM.test(l) || /^\s+\S/.test(l))) {
        const item = ITEM.exec(part);
        if (item) {
          items.push(item[2] ?? "");
        } else {
          // A wrapped or nested line belongs to the item above it.
          items[items.length - 1] += ` ${part.trim()}`;
        }
      }
      const List = ordered ? "ol" : "ul";
      out.push(
        <List key={key} start={ordered ? Number.parseInt(line, 10) : undefined}>
          {items.map((item, n) => (
            <li key={n}>{inline(item)}</li>
          ))}
        </List>,
      );
    } else {
      const paragraph = take(
        (l) => Boolean(l.trim()) && !HEADING.test(l) && !ITEM.test(l) && !/^(\||```)/.test(l),
      );
      out.push(<p key={key}>{inline(paragraph.join(" "))}</p>);
    }
  }
  return out;
}
