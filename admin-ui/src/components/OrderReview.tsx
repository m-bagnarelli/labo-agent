import { useState } from "react";
import { CheckIcon } from "lucide-react";

import type { Corrections, Decision, QueuedOrder } from "../lib/labwinExports";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";

type Props = {
  order: QueuedOrder;
  insurers: string[];
  busy: boolean;
  onDecide: (order: QueuedOrder, decision: Decision) => Promise<void>;
};

/** Approve, correct or reject one queued order (ADR 0111). A correction asks for approval again. */
export function OrderReview({ order, insurers, busy, onDecide }: Props) {
  const [open, setOpen] = useState<"correct" | "reject" | null>(null);
  if (order.review === "rejected") return null;
  const close = () => setOpen(null);
  const decide = async (decision: Decision) => {
    await onDecide(order, decision);
    close();
  };
  return (
    <div className="flex flex-wrap justify-end gap-2">
      {order.review === "pending" ? (
        <Button size="sm" disabled={busy || order.held_reasons.length > 0} onClick={() => void decide({ action: "approve" })}>
          <CheckIcon />
          Aprobar
        </Button>
      ) : null}
      <Button size="sm" variant="outline" disabled={busy} onClick={() => setOpen("correct")}>
        Corregir
      </Button>
      <Button size="sm" variant="outline" disabled={busy} onClick={() => setOpen("reject")}>
        Rechazar
      </Button>
      <Dialog open={open !== null} onOpenChange={(next) => (next ? undefined : close())}>
        <DialogContent>
          {open === "correct" ? <CorrectForm order={order} insurers={insurers} busy={busy} onDecide={decide} /> : null}
          {open === "reject" ? <RejectForm order={order} busy={busy} onDecide={decide} /> : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

type FormProps = { order: QueuedOrder; busy: boolean; onDecide: (decision: Decision) => Promise<void> };

function CorrectForm({ order, insurers, busy, onDecide }: FormProps & { insurers: string[] }) {
  const [name, setName] = useState(order.patient);
  const [dni, setDni] = useState(order.dni);
  const [insurer, setInsurer] = useState(order.insurer);
  const [removed, setRemoved] = useState<string[]>([]);
  const corrections: Corrections = {
    ...(name.trim() && name.trim() !== order.patient ? { full_name: name.trim() } : {}),
    ...(dni.trim() !== order.dni ? { dni: dni.trim() } : {}),
    ...(insurer !== order.insurer ? { insurer } : {}),
    ...(removed.length > 0 ? { removed_practices: removed } : {}),
  };
  const validDni = dni.trim() === order.dni || /^\d{7,8}$/.test(dni.trim());
  const canSave = Object.keys(corrections).length > 0 && validDni && removed.length < order.practices.length;
  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        void onDecide({ action: "correct", corrections });
      }}
    >
      <DialogHeader>
        <DialogTitle>Corregir la orden</DialogTitle>
        <DialogDescription>Después de corregirla hay que aprobarla.</DialogDescription>
      </DialogHeader>
      <div className="grid gap-2">
        <Label htmlFor="review-name">Paciente (APELLIDO, NOMBRE)</Label>
        <Input id="review-name" value={name} onChange={(event) => setName(event.target.value)} />
      </div>
      <div className="grid gap-2">
        <Label htmlFor="review-dni">DNI, sin puntos</Label>
        <Input
          id="review-dni"
          inputMode="numeric"
          value={dni}
          aria-invalid={!validDni}
          onChange={(event) => setDni(event.target.value)}
        />
      </div>
      <div className="grid gap-2">
        <Label htmlFor="review-insurer">Cobertura</Label>
        <Select value={insurer} onValueChange={setInsurer}>
          <SelectTrigger id="review-insurer" className="w-full">
            <SelectValue placeholder="Cobertura" />
          </SelectTrigger>
          <SelectContent>
            {insurers.map((option) => (
              <SelectItem key={option} value={option}>
                {option}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <fieldset className="grid gap-2">
        <legend className="mb-2 text-sm font-medium">Prácticas de la orden</legend>
        {order.practices.map((practice) => (
          <Label key={practice} className="font-normal">
            <Checkbox
              checked={!removed.includes(practice)}
              onCheckedChange={(checked) =>
                setRemoved((current) => (checked === true ? current.filter((p) => p !== practice) : [...current, practice]))
              }
            />
            {practice}
          </Label>
        ))}
      </fieldset>
      <DialogFooter>
        <Button type="submit" disabled={busy || !canSave}>
          Guardar corrección
        </Button>
      </DialogFooter>
    </form>
  );
}

function RejectForm({ order, busy, onDecide }: FormProps) {
  const [note, setNote] = useState("");
  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        void onDecide({ action: "reject", note: note.trim() });
      }}
    >
      <DialogHeader>
        <DialogTitle>Rechazar la orden</DialogTitle>
        <DialogDescription>
          {order.patient || "Esta orden"} no va a salir en ningún archivo y no se puede deshacer. El paciente no recibe un
          aviso automático: escribile desde la conversación.
        </DialogDescription>
      </DialogHeader>
      <div className="grid gap-2">
        <Label htmlFor="review-note">Motivo</Label>
        <Textarea id="review-note" maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
      </div>
      <DialogFooter>
        <Button type="submit" variant="destructive" disabled={busy || !note.trim()}>
          Rechazar orden
        </Button>
      </DialogFooter>
    </form>
  );
}
