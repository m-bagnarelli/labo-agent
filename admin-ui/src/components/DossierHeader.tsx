import type { ConversationDetailOut } from "../lib/types";
import { stateLabel } from "../lib/states";
import { formatPhone, formatWait } from "../lib/time";

type Props = {
  detail: ConversationDetailOut;
};

export function DossierHeader({ detail }: Props) {
  return (
    <header className="border-b border-(--line) px-4 py-4">
      <h2 className="font-sans text-lg font-semibold">Expediente</h2>
      <p className="mt-1 font-mono text-[11px] text-(--text-faint)">{formatPhone(detail.wa_phone)}</p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Badge>{stateLabel(detail.state)}</Badge>
        <Badge tone={detail.labwin_backend === "mock" ? "accent" : "plain"}>
          {`LabWin ${detail.labwin_backend}`}
        </Badge>
        {detail.labwin_write_status ? (
          <Badge tone={writeTone(detail.labwin_write_status)}>{statusLabel(detail.labwin_write_status)}</Badge>
        ) : null}
      </div>
      <p className="mt-2 text-xs text-(--text-muted)">
        En este estado hace {formatWait(detail.state_changed_at)}
        {detail.sede_name ? ` · ${detail.sede_name}` : ""}
      </p>
    </header>
  );
}

export function LabwinError({ message }: { message: string }) {
  return (
    <section className="border-b border-(--fail) bg-(--fail-bg) px-4 py-3 text-sm">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-(--fail)">Error LabWin</p>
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
      ? "border-(--accent) text-(--accent-fg) bg-(--accent)"
      : tone === "fail"
        ? "border-(--fail) text-(--fail)"
        : tone === "ok"
          ? "border-(--ok) text-(--ok)"
          : "border-(--line-strong) text-(--text-muted)";
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${cls}`}>
      {children}
    </span>
  );
}
