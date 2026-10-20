import type { Inquiry } from "../lib/types";
import { inquiryLine, type InquiryTone } from "../lib/inquiries";
import { Badge } from "@/components/ui/badge";
import { DossierSection } from "./DossierFacts";

const BADGE: Record<InquiryTone, "ok" | "secondary" | "outline"> = {
  ok: "ok",
  no: "secondary",
  neutral: "outline",
};

/** What the patient asked the bot, from its tool calls (ADR 0080 amendment): hours, insurers, studies, why it
 * handed off. Only what a tool answered shows; prices, for one, have no tool. */
export function DossierInquiries({ inquiries }: { inquiries: Inquiry[] }) {
  return (
    <DossierSection title="Consultó">
      <ul className="mt-3 flex list-disc flex-col gap-2 pl-5 text-sm marker:text-muted-foreground">
        {inquiries.map((item, index) => {
          const line = inquiryLine(item);
          return (
            // Items are distinct by construction (the server dedupes); the index keeps equal wordings apart.
            // A list item (not flex) keeps its bullet; the chip flows after the text.
            <li key={`${index}-${line.text}`} className="break-words">
              {line.text}
              {line.answer ? (
                <Badge variant={BADGE[line.tone]} className="ml-2 align-middle">
                  {line.answer}
                </Badge>
              ) : null}
            </li>
          );
        })}
      </ul>
    </DossierSection>
  );
}
