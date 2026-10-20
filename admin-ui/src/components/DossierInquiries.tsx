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
      <ul className="mt-3 flex flex-col gap-2 text-sm">
        {inquiries.map((item, index) => {
          const line = inquiryLine(item);
          return (
            // Items are distinct by construction (the server dedupes); the index keeps equal wordings apart.
            <li key={`${index}-${line.text}`} className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="min-w-0 break-words">{line.text}</span>
              {line.answer ? <Badge variant={BADGE[line.tone]}>{line.answer}</Badge> : null}
            </li>
          );
        })}
      </ul>
    </DossierSection>
  );
}
