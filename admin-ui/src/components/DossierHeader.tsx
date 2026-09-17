import type { ConversationDetailOut } from "../lib/types";
import { formatPhone, formatWait } from "../lib/time";

type Props = {
  detail: ConversationDetailOut;
};

export function DossierHeader({ detail }: Props) {
  return (
    <header className="border-b border-[var(--line)] px-4 py-4">
      <h2 className="font-sans text-lg font-semibold">Expediente</h2>
      <p className="mt-1 font-mono text-[11px] text-[var(--text-faint)]">{formatPhone(detail.wa_phone)}</p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Badge>{detail.state.replaceAll("_", " ")}</Badge>
        <Badge tone={detail.labwin_backend === "mock" ? "accent" : "plain"}>
          {`LabWin ${detail.labwin_backend}`}
        </Badge>
        {detail.labwin_write_status ? (
          <Badge tone={writeTone(detail.labwin_write_status)}>{statusLabel(detail.labwin_write_status)}</Badge>
        ) : null}
      </div>
      <p className="mt-2 text-xs text-[var(--text-muted)]">
        En este estado hace {formatWait(detail.state_changed_at)}
        {detail.sede_name ? ` · ${detail.sede_name}` : ""}
      </p>
    </header>
  );
}

export function LabwinError({ message }: { message: string }) {
  return (
    <section className="border-b border-[var(--fail)] bg-[var(--fail-bg)] px-4 py-3 text-sm">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--fail)]">Error LabWin</p>
      <p className="mt-1">{message}</p>
    </section>
  );
}

function writeTone(status: string): BadgeTone {
  if (status === "failed") return "fail";
  if (status === "success") return "ok";
  return "plain";
}

function statusLabel(status: string): string {
  if (status === "success") return "write ok";
  if (status === "failed") return "write failed";
  if (status === "dry_run") return "dry run";
  return status;
}

type BadgeTone = "plain" | "accent" | "fail" | "ok";

function Badge({ children, tone = "plain" }: { children: string; tone?: BadgeTone }) {
  const cls =
    tone === "accent"
      ? "border-[var(--accent)] text-[var(--accent-fg)] bg-[var(--accent)]"
      : tone === "fail"
        ? "border-[var(--fail)] text-[var(--fail)]"
        : tone === "ok"
          ? "border-[var(--ok)] text-[var(--ok)]"
          : "border-[var(--line-strong)] text-[var(--text-muted)]";
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${cls}`}>
      {children}
    </span>
  );
}
