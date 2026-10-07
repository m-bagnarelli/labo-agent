import type { ReactNode } from "react";
import { ArrowLeftIcon, BookmarkIcon, FlaskConicalIcon, ShieldCheckIcon, type LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";

export type SettingsView = "coverage" | "practices" | "aliases";

const SECTIONS: { view: SettingsView; href: string; label: string; icon: LucideIcon }[] = [
  { view: "coverage", href: "#/config", label: "Obras sociales", icon: ShieldCheckIcon },
  { view: "practices", href: "#/config/practicas", label: "Prácticas", icon: FlaskConicalIcon },
  { view: "aliases", href: "#/config/nombres", label: "Nombres recordados", icon: BookmarkIcon },
];

type Props = { view: SettingsView; children: ReactNode };

/** The laboratory's configuration behind the gear (ADR 0082): its own section nav, beside on wide screens, on top on narrow ones. */
export function SettingsLayout({ view, children }: Props) {
  return (
    <div className="grid min-h-0 flex-1 grid-rows-[auto_minmax(0,1fr)] lg:grid-cols-[232px_minmax(0,1fr)] lg:grid-rows-1">
      <nav
        aria-label="Configuración"
        className="flex gap-1 overflow-x-auto border-b px-3 py-2 lg:flex-col lg:overflow-x-visible lg:border-r lg:border-b-0 lg:py-4"
      >
        <Button asChild variant="ghost" size="sm" className="justify-start text-muted-foreground">
          <a href="#/">
            <ArrowLeftIcon data-icon="inline-start" />
            Conversaciones
          </a>
        </Button>
        <p className="mt-4 mb-1 hidden px-2.5 text-[11px] font-medium tracking-wider text-muted-foreground uppercase lg:block">
          Laboratorio
        </p>
        {SECTIONS.map(({ view: section, href, label, icon: Icon }) => (
          <Button
            key={section}
            asChild
            variant="ghost"
            className="justify-start gap-2.5 aria-[current=page]:bg-muted aria-[current=page]:font-medium"
          >
            <a href={href} aria-current={view === section ? "page" : undefined}>
              <Icon data-icon="inline-start" className="text-muted-foreground group-aria-[current=page]/button:text-foreground" />
              {label}
            </a>
          </Button>
        ))}
      </nav>
      <div className="flex min-h-0 flex-col">{children}</div>
    </div>
  );
}
