import { useState, type FormEvent } from "react";
import { PlusIcon, TriangleAlertIcon, XIcon } from "lucide-react";

import { EMPTY_ENTRY, type CoverageEntry, type CoverageEntryOut, type Finding, type WriteResult } from "../lib/coverage";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldGroup, FieldLabel, FieldSet, FieldLegend } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { WhatsAppText } from "./WhatsAppText";

const WHATSAPP_LIMIT = 4096;

const NOTICE_LIMIT = 500;
const MAX_CHARGES = 10;

type ChargeDraft = { id: string; concept: string; amount: string };

type Draft = Omit<CoverageEntry, "order_validity_days" | "order_charges"> & {
  order_validity_days: string;
  order_charges: ChargeDraft[];
};

function toDraft(entry: CoverageEntry): Draft {
  return {
    ...entry,
    order_validity_days: entry.order_validity_days?.toString() ?? "",
    order_charges: entry.order_charges.map((charge) => ({
      id: crypto.randomUUID(),
      concept: charge.concept,
      amount: String(charge.amount),
    })),
  };
}

/** Whole pesos as typed: «25.000», «$25000» and «25000» are 25000. Cents
 * («3.000,00», «25000.5») are not a whole amount: NaN, so the row is refused. */
function amountOf(text: string): number {
  if (/[.,]\d{1,2}\s*$/.test(text.trim())) return Number.NaN;
  return Number(text.replace(/[^\d]/g, ""));
}

function fromDraft(draft: Draft): CoverageEntry {
  const days = draft.order_validity_days.trim();
  return {
    ...draft,
    order_validity_days: days ? Number(days) : null,
    // A row left blank is not a charge.
    order_charges: draft.order_charges
      .filter((charge) => charge.concept.trim() || charge.amount.trim())
      .map((charge) => ({ concept: charge.concept.trim(), amount: amountOf(charge.amount) })),
  };
}

function hasBadCharge(charges: ChargeDraft[]): boolean {
  return charges.some(
    (charge) =>
      (charge.concept.trim() || charge.amount.trim()) && (!charge.concept.trim() || !(amountOf(charge.amount) > 0)),
  );
}

export type SaveRequest = {
  entry: CoverageEntry;
  dryRun: boolean;
};

type Props = {
  /** The row being edited; null for a new insurer. */
  entry: CoverageEntryOut | null;
  open: boolean;
  canEdit: boolean;
  /** Why the last save failed, shown in the sheet (the page is behind it). */
  error: string | null;
  onOpenChange: (open: boolean) => void;
  /** Runs the write; resolves null when it failed (the caller shows why). */
  onSave: (request: SaveRequest) => Promise<WriteResult | null>;
  onDelete: () => Promise<boolean>;
};

/** Add, edit or delete one insurer. Warnings are reviewed before saving. */
export function CoverageEditor(props: Props) {
  // Remount per row so the draft starts from that row.
  return <EditorSheet key={props.open ? (props.entry?.key ?? "__new__") : "__closed__"} {...props} />;
}

function EditorSheet({ entry, open, canEdit, error, onOpenChange, onSave, onDelete }: Props) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(entry ?? EMPTY_ENTRY));
  const [review, setReview] = useState<Finding[] | null>(null);
  const [busy, setBusy] = useState(false);
  const isNew = entry === null;
  const readOnly = !canEdit;

  const set = <K extends keyof Draft>(field: K, value: Draft[K]) => {
    setReview(null);
    setDraft((current) => ({ ...current, [field]: value }));
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (readOnly || busy) return;
    setBusy(true);
    try {
      const request = fromDraft(draft);
      if (review === null) {
        const preview = await onSave({ entry: request, dryRun: true });
        if (preview === null) return;
        if (preview.findings.length > 0) {
          setReview(preview.findings);
          return;
        }
      }
      const saved = await onSave({ entry: request, dryRun: false });
      if (saved !== null) onOpenChange(false);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      if (await onDelete()) onOpenChange(false);
    } finally {
      setBusy(false);
    }
  };

  const tooLong = draft.conditions_text.length > WHATSAPP_LIMIT;
  const noticeTooLong = draft.patient_notice.length > NOTICE_LIMIT;
  const badCharge = hasBadCharge(draft.order_charges);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 data-[side=right]:sm:max-w-xl">
        <form onSubmit={(event) => void submit(event)} className="flex min-h-0 flex-1 flex-col">
          <SheetHeader className="border-b">
            <SheetTitle>{isNew ? "Nueva obra social" : entry.name}</SheetTitle>
            <SheetDescription>
              {readOnly
                ? "Solo lectura: los cambios los hace un admin del laboratorio."
                : "Lo que el bot usa para responder si trabajan con esta cobertura."}
            </SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="coverage-name">Nombre</FieldLabel>
                <Input
                  id="coverage-name"
                  name="name"
                  value={draft.name}
                  onChange={(event) => set("name", event.target.value)}
                  required
                  maxLength={255}
                  autoComplete="off"
                  disabled={readOnly}
                />
                <FieldDescription>
                  Como la escribe el paciente o la orden. El bot también reconoce el nombre seguido de un plan
                  («OSDE 210»).
                </FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor="coverage-acronym">Sigla u otros nombres</FieldLabel>
                <Input
                  id="coverage-acronym"
                  name="acronym"
                  value={draft.acronym}
                  onChange={(event) => set("acronym", event.target.value)}
                  maxLength={64}
                  autoComplete="off"
                  disabled={readOnly}
                />
                <FieldDescription>
                  Separados por coma («UCMQ, EMECA»). El bot reconoce cada uno como la obra social; si dos obras
                  sociales comparten uno, le ofrece al paciente las dos para elegir.
                </FieldDescription>
              </Field>
              <div className="grid gap-2">
                <div className="grid grid-cols-2 gap-4">
                  <Field>
                    <FieldLabel htmlFor="coverage-mutual">Código Mutual</FieldLabel>
                    <Input
                      id="coverage-mutual"
                      name="mutual_code"
                      value={draft.mutual_code}
                      onChange={(event) => set("mutual_code", event.target.value)}
                      maxLength={32}
                      autoComplete="off"
                      className="font-mono"
                      disabled={readOnly}
                      aria-describedby="coverage-code-help"
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="coverage-code">Código LabWin</FieldLabel>
                    <Input
                      id="coverage-code"
                      name="labwin_code"
                      value={draft.labwin_code}
                      onChange={(event) => set("labwin_code", event.target.value)}
                      maxLength={32}
                      autoComplete="off"
                      className="font-mono"
                      disabled={readOnly}
                      aria-describedby="coverage-code-help"
                    />
                  </Field>
                </div>
                <FieldDescription id="coverage-code-help">
                  El bot usa el Código LabWin y, si está vacío, el Mutual. Sin ninguno, las altas se derivan.
                </FieldDescription>
              </div>
              <Field className="max-w-64">
                <FieldLabel htmlFor="coverage-validity">Vencimiento de la orden (días)</FieldLabel>
                <Input
                  id="coverage-validity"
                  name="order_validity_days"
                  value={draft.order_validity_days}
                  onChange={(event) => set("order_validity_days", event.target.value)}
                  inputMode="numeric"
                  pattern="\d{1,4}"
                  maxLength={4}
                  autoComplete="off"
                  disabled={readOnly}
                  aria-describedby="coverage-validity-help"
                />
                <FieldDescription id="coverage-validity-help">Vacío si no está definido.</FieldDescription>
              </Field>
              <FieldSet>
                <FieldLegend variant="label">Condiciones</FieldLegend>
                <Field orientation="horizontal">
                  <Checkbox
                    id="coverage-auth"
                    name="requires_authorization"
                    checked={draft.requires_authorization}
                    onCheckedChange={(value) => set("requires_authorization", value === true)}
                    disabled={readOnly}
                  />
                  <FieldLabel htmlFor="coverage-auth" className="font-normal">
                    Requiere autorización previa
                  </FieldLabel>
                </Field>
                <Field orientation="horizontal">
                  <Checkbox
                    id="coverage-photo"
                    name="accepts_photo_order"
                    checked={draft.accepts_photo_order}
                    onCheckedChange={(value) => set("accepts_photo_order", value === true)}
                    disabled={readOnly}
                  />
                  <FieldLabel htmlFor="coverage-photo" className="font-normal">
                    Acepta la orden por foto
                  </FieldLabel>
                </Field>
              </FieldSet>
              <Field data-invalid={tooLong || undefined}>
                <FieldLabel htmlFor="coverage-conditions">Condiciones de atención</FieldLabel>
                <Textarea
                  id="coverage-conditions"
                  name="conditions_text"
                  value={draft.conditions_text}
                  onChange={(event) => set("conditions_text", event.target.value)}
                  rows={6}
                  disabled={readOnly}
                  aria-invalid={tooLong || undefined}
                  aria-describedby="coverage-conditions-help"
                />
                <FieldDescription id="coverage-conditions-help">
                  El bot lo cita tal cual. Formato de WhatsApp: *negrita*, _cursiva_.{" "}
                  <span className="tabular">
                    {draft.conditions_text.length}/{WHATSAPP_LIMIT}
                  </span>
                </FieldDescription>
              </Field>
              {draft.conditions_text.trim() ? (
                <section aria-label="Así lo ve el paciente" className="grid gap-1.5">
                  <p className="text-xs font-medium text-muted-foreground">Así lo ve el paciente</p>
                  <div className="rounded-lg bg-muted px-3 py-2">
                    <WhatsAppText text={draft.conditions_text.trim()} />
                  </div>
                </section>
              ) : null}
              <ChargesField
                charges={draft.order_charges}
                readOnly={readOnly}
                invalid={badCharge}
                onChange={(charges) => set("order_charges", charges)}
              />
              <Field data-invalid={noticeTooLong || undefined}>
                <FieldLabel htmlFor="coverage-notice">Aviso al paciente</FieldLabel>
                <Textarea
                  id="coverage-notice"
                  name="patient_notice"
                  value={draft.patient_notice}
                  onChange={(event) => set("patient_notice", event.target.value)}
                  rows={2}
                  disabled={readOnly}
                  aria-invalid={noticeTooLong || undefined}
                  aria-describedby="coverage-notice-help"
                />
                <FieldDescription id="coverage-notice-help">
                  Una frase corta que el bot dice tal cual cuando confirma que trabajan con esta cobertura y al
                  cerrar el pedido, por ejemplo «Concurrir con DNI y credencial».{" "}
                  <span className="tabular">
                    {draft.patient_notice.length}/{NOTICE_LIMIT}
                  </span>
                </FieldDescription>
              </Field>
            </FieldGroup>
          </div>
          {canEdit ? (
            <SheetFooter className="border-t">
              {error ? (
                <Alert variant="destructive" aria-live="polite">
                  <TriangleAlertIcon />
                  <AlertTitle>{error}</AlertTitle>
                </Alert>
              ) : null}
              {review ? (
                <Alert aria-live="polite">
                  <TriangleAlertIcon />
                  <AlertTitle>Revisá antes de guardar</AlertTitle>
                  <AlertDescription>
                    <ul className="list-disc pl-4">
                      {review.map((finding) => (
                        <li key={`${finding.code}-${finding.name}-${finding.message}`}>{finding.message}</li>
                      ))}
                    </ul>
                  </AlertDescription>
                </Alert>
              ) : null}
              <div className="flex items-center justify-between gap-2">
                {isNew ? (
                  <span />
                ) : (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button type="button" variant="ghost" className="text-destructive" disabled={busy}>
                        Eliminar
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>¿Eliminar {entry.name}?</AlertDialogTitle>
                        <AlertDialogDescription>
                          Desde ahora, si un paciente la nombra, el bot le va a responder que el laboratorio no
                          trabaja con esa obra social. Se puede deshacer desde el historial.
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>Cancelar</AlertDialogCancel>
                        <AlertDialogAction variant="destructive" onClick={() => void remove()}>
                          Eliminar
                        </AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                )}
                <div className="flex gap-2">
                  <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                    Cancelar
                  </Button>
                  <Button type="submit" disabled={busy || noticeTooLong || badCharge}>
                    {review ? "Guardar igual" : isNew ? "Agregar" : "Guardar cambios"}
                  </Button>
                </div>
              </div>
            </SheetFooter>
          ) : null}
        </form>
      </SheetContent>
    </Sheet>
  );
}

type ChargesProps = {
  charges: ChargeDraft[];
  readOnly: boolean;
  invalid: boolean;
  onChange: (charges: ChargeDraft[]) => void;
};

/** An insurer's per-order charges as editable rows: concept and amount (ADR 0106). */
function ChargesField({ charges, readOnly, invalid, onChange }: ChargesProps) {
  const setCharge = (id: string, field: "concept" | "amount", value: string) =>
    onChange(charges.map((charge) => (charge.id === id ? { ...charge, [field]: value } : charge)));
  const addCharge = () => onChange([...charges, { id: crypto.randomUUID(), concept: "", amount: "" }]);
  const removeCharge = (id: string) => onChange(charges.filter((charge) => charge.id !== id));

  return (
    <FieldSet data-invalid={invalid || undefined}>
      <FieldLegend variant="label">Cargos por pedido</FieldLegend>
      <FieldDescription>
        Lo que el paciente paga aparte de los estudios, por ejemplo APB o material descartable. En pesos, sin centavos.
      </FieldDescription>
      {charges.map((charge, index) => (
        <div key={charge.id} className="flex items-end gap-2">
          <Field className="flex-1">
            <FieldLabel htmlFor={`coverage-charge-concept-${charge.id}`} className="sr-only">
              Concepto {index + 1}
            </FieldLabel>
            <Input
              id={`coverage-charge-concept-${charge.id}`}
              value={charge.concept}
              onChange={(event) => setCharge(charge.id, "concept", event.target.value)}
              placeholder="APB"
              maxLength={60}
              autoComplete="off"
              disabled={readOnly}
            />
          </Field>
          <Field className="w-32">
            <FieldLabel htmlFor={`coverage-charge-amount-${charge.id}`} className="sr-only">
              Monto {index + 1}
            </FieldLabel>
            <Input
              id={`coverage-charge-amount-${charge.id}`}
              value={charge.amount}
              onChange={(event) => setCharge(charge.id, "amount", event.target.value)}
              placeholder="25000"
              inputMode="numeric"
              autoComplete="off"
              disabled={readOnly}
              className="tabular"
            />
          </Field>
          {readOnly ? null : (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={() => removeCharge(charge.id)}
              aria-label={`Quitar ${charge.concept.trim() || `el cargo ${index + 1}`}`}
            >
              <XIcon />
            </Button>
          )}
        </div>
      ))}
      {readOnly || charges.length >= MAX_CHARGES ? null : (
        <Button type="button" variant="outline" size="sm" onClick={addCharge} className="justify-self-start">
          <PlusIcon />
          Agregar cargo
        </Button>
      )}
      {invalid ? (
        <FieldDescription className="text-destructive">
          Cada cargo necesita concepto y un monto en pesos, sin centavos.
        </FieldDescription>
      ) : null}
    </FieldSet>
  );
}
