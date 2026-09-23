import { CheckIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Bubble, BubbleContent } from "@/components/ui/bubble";
import { cn } from "@/lib/utils";

/** Decorative console preview beside the login form. Fictional patient, no real data. */

const QUEUE = [
  { label: "Necesitan persona", count: 2, variant: "human", tone: "text-human" },
  { label: "Cargar el alta a mano", count: 1, variant: "destructive", tone: "text-destructive" },
  { label: "En curso", count: 6, variant: "secondary", tone: "text-muted-foreground" },
  { label: "Confirmadas", count: 14, variant: "ok", tone: "text-ok" },
] as const;

const THREAD = [
  { from: "patient", text: "Hola! Quiero hacerme estos análisis, les mando la orden." },
  { from: "agent", text: "Leí la orden: hemograma y glucemia. ¿Con qué cobertura te atendés?" },
  { from: "patient", text: "OSDE 210" },
  { from: "agent", text: "Listo, quedó registrada. Protocolo 104233." },
] as const;

export function LoginPreview() {
  return (
    <aside
      aria-hidden
      className="relative hidden overflow-hidden border-l bg-muted/60 lg:flex lg:flex-col lg:items-center lg:justify-center lg:gap-12 lg:p-12"
    >
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(var(--border)_1px,transparent_1px)] bg-size-[18px_18px] mask-[radial-gradient(ellipse_at_center,black_35%,transparent_75%)]" />
      <div className="pointer-events-none absolute top-1/4 left-1/2 size-96 -translate-x-1/2 rounded-full bg-primary/25 blur-3xl dark:bg-primary/10" />

      <div className="relative grid w-full max-w-xl grid-cols-[13rem_minmax(0,1fr)] items-center">
        <div className="z-10 -mr-5 rounded-xl border bg-card p-3 shadow-lg">
          <p className="px-1 pb-2 text-xs font-medium text-muted-foreground">Conversaciones</p>
          <ul className="flex flex-col gap-1">
            {QUEUE.map((group) => (
              <li
                key={group.label}
                className="flex items-center justify-between gap-2 rounded-md px-1 py-1 text-sm"
              >
                <span className={cn("truncate", group.tone)}>{group.label}</span>
                <Badge variant={group.variant} className="tabular">
                  {group.count}
                </Badge>
              </li>
            ))}
          </ul>
        </div>

        <div className="rounded-xl border bg-card shadow-xl">
          <div className="flex items-center gap-3 border-b py-3 pr-4 pl-8">
            <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-patient/10 text-xs font-semibold text-patient">
              MF
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-semibold">María F.</p>
              <p className="truncate text-xs text-muted-foreground">Sede Centro · WhatsApp</p>
            </div>
            <Badge variant="ok">
              <CheckIcon data-icon="inline-start" />
              Confirmada
            </Badge>
          </div>
          <div className="flex flex-col gap-2 py-4 pr-4 pl-8">
            {THREAD.map((message) => (
              <Bubble
                key={message.text}
                variant={message.from === "patient" ? "outline" : "muted"}
                align={message.from === "patient" ? "start" : "end"}
                className="max-w-[85%]"
              >
                <BubbleContent className="text-sm">{message.text}</BubbleContent>
              </Bubble>
            ))}
          </div>
        </div>
      </div>

      <div className="relative max-w-md text-center">
        <p className="font-heading text-xl font-semibold tracking-tight text-balance">
          El agente atiende por WhatsApp.
        </p>
        <p className="mt-2 text-sm text-balance text-muted-foreground">
          Vos te ocupás de lo que necesita una persona: derivadas, altas a mano y consultas que el
          agente no resuelve solo.
        </p>
      </div>
    </aside>
  );
}
