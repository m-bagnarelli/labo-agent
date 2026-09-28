import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

// WhatsApp's inline marks: *bold*, _italic_, ~strike~, ```mono```. A mark
// only opens after a boundary and never spans lines, as in the app.
const MARKS = /(```[^`\n]+```|\*[^*\n]+\*|_[^_\n]+_|~[^~\n]+~)/g;

function renderLine(line: string, key: number): ReactNode[] {
  const parts = line.split(MARKS);
  return parts.map((part, index) => {
    const id = `${key}-${index}`;
    if (part.startsWith("```") && part.endsWith("```") && part.length > 6) {
      return (
        <code key={id} className="font-mono">
          {part.slice(3, -3)}
        </code>
      );
    }
    const inner = part.slice(1, -1);
    if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) return <strong key={id}>{inner}</strong>;
    if (part.length > 2 && part.startsWith("_") && part.endsWith("_")) return <em key={id}>{inner}</em>;
    if (part.length > 2 && part.startsWith("~") && part.endsWith("~")) return <s key={id}>{inner}</s>;
    return part;
  });
}

type Props = { text: string; className?: string };

/** Curated text as the patient sees it on WhatsApp (quoted verbatim, principle 4). */
export function WhatsAppText({ text, className }: Props) {
  const lines = text.split("\n");
  return (
    <p className={cn("text-sm leading-relaxed break-words whitespace-pre-wrap", className)}>
      {lines.map((line, index) => (
        <span key={index}>
          {renderLine(line, index)}
          {index < lines.length - 1 ? "\n" : null}
        </span>
      ))}
    </p>
  );
}
