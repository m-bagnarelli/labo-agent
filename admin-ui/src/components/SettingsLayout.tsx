import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowLeftIcon,
  BanknoteIcon,
  BookmarkIcon,
  CalendarDaysIcon,
  ClipboardListIcon,
  FlaskConicalIcon,
  ShieldCheckIcon,
  UserRoundIcon,
  UsersRoundIcon,
  type LucideIcon,
} from "lucide-react";

import { getConfigSummary, onConfigChange, type ConfigSummary } from "../lib/settings";
import { Button } from "@/components/ui/button";

export type SettingsView = "coverage" | "practices" | "aliases" | "prices" | "preparations" | "agendas" | "operators" | "profile";

type Section = {
  view: SettingsView;
  href: string;
  label: string;
  icon: LucideIcon;
  count?: keyof ConfigSummary;
  adminOnly?: boolean;
};

const SECTIONS: { title: string; sections: Section[] }[] = [
  {
    title: "Laboratorio",
    sections: [
      { view: "coverage", href: "#/config", label: "Obras sociales", icon: ShieldCheckIcon, count: "coverage" },
      { view: "practices", href: "#/config/practicas", label: "Prácticas", icon: FlaskConicalIcon, count: "practices" },
      { view: "aliases", href: "#/config/sinonimos", label: "Sinónimos", icon: BookmarkIcon, count: "aliases" },
      { view: "prices", href: "#/config/precios", label: "Precios", icon: BanknoteIcon, count: "prices" },
      { view: "preparations", href: "#/config/preparaciones", label: "Preparaciones", icon: ClipboardListIcon },
      { view: "agendas", href: "#/config/agendas", label: "Agendas", icon: CalendarDaysIcon },
      { view: "operators", href: "#/config/usuarios", label: "Usuarios", icon: UsersRoundIcon, adminOnly: true },
    ],
  },
  {
    title: "Cuenta",
    sections: [{ view: "profile", href: "#/perfil", label: "Mi perfil", icon: UserRoundIcon }],
  },
];

// «1.306», with the thousands separator.
const COUNT_FORMAT = new Intl.NumberFormat("es-AR");

type Props = { view: SettingsView; isAdmin: boolean; children: ReactNode };

/** The laboratory's configuration behind the gear (ADR 0082) and the operator's own account (ADR 0085): one section nav, beside on wide screens, on top on narrow ones. */
export function SettingsLayout({ view, isAdmin, children }: Props) {
  const nav = useRef<HTMLElement>(null);
  const [summary, setSummary] = useState<ConfigSummary | null>(null);

  // Counts load once and again after a page saves; a failure just leaves them out.
  useEffect(() => {
    let controller = new AbortController();
    const load = () => {
      controller.abort();
      controller = new AbortController();
      getConfigSummary(controller.signal).then(setSummary, () => {});
    };
    load();
    const stop = onConfigChange(load);
    return () => {
      stop();
      controller.abort();
    };
  }, []);

  // On narrow screens the nav is a scrolling row: keep the current page in sight.
  useEffect(() => {
    nav.current?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [view]);

  return (
    <div className="grid min-h-0 flex-1 grid-rows-[auto_minmax(0,1fr)] lg:grid-cols-[232px_minmax(0,1fr)] lg:grid-rows-1">
      <nav
        ref={nav}
        aria-label="Configuración"
        className="flex gap-1 overflow-x-auto border-b px-3 py-2 lg:flex-col lg:overflow-x-visible lg:border-r lg:border-b-0 lg:py-4"
      >
        <Button asChild variant="ghost" size="sm" className="justify-start text-muted-foreground">
          <a href="#/">
            <ArrowLeftIcon data-icon="inline-start" />
            Conversaciones
          </a>
        </Button>
        {SECTIONS.map(({ title, sections }) => (
          // «Usuarios» only for an admin (ADR 0085).
          <Fragment key={title}>
            <p className="mt-4 mb-1 hidden px-2.5 text-[11px] font-medium tracking-wider text-muted-foreground uppercase lg:block">
              {title}
            </p>
            {sections.filter((section) => isAdmin || !section.adminOnly).map(({ view: section, href, label, icon: Icon, count }) => (
              <Button
                key={section}
                asChild
                variant="ghost"
                className="justify-start gap-2.5 aria-[current=page]:bg-muted aria-[current=page]:font-medium"
              >
                <a href={href} aria-current={view === section ? "page" : undefined}>
                  <Icon data-icon="inline-start" className="text-muted-foreground group-aria-[current=page]/button:text-foreground" />
                  <span className="min-w-0 truncate">{label}</span>
                  {summary && count ? (
                    <span className="tabular ml-auto shrink-0 pl-3 font-mono text-xs font-normal text-muted-foreground">
                      {COUNT_FORMAT.format(summary[count])}
                    </span>
                  ) : null}
                </a>
              </Button>
            ))}
          </Fragment>
        ))}
      </nav>
      <div className="flex min-h-0 flex-col">{children}</div>
    </div>
  );
}

type PageProps = { title: string; description?: ReactNode; actions?: ReactNode; children: ReactNode };

/** One configuration page: title, one line on what it is for, its actions on the right, then the content. */
export function SettingsPage({ title, description, actions, children }: PageProps) {
  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="grid grid-cols-[minmax(0,1fr)] gap-5 px-4 py-7 sm:px-10">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="grid max-w-2xl min-w-0 flex-1 basis-80 gap-1">
            <h2 className="font-heading text-xl font-semibold tracking-tight">{title}</h2>
            {description ? <p className="text-sm text-pretty text-muted-foreground">{description}</p> : null}
          </div>
          {actions ? <div className="flex max-w-full shrink-0 flex-wrap gap-2">{actions}</div> : null}
        </header>
        {children}
      </div>
    </main>
  );
}
