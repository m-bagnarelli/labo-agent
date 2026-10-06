import { useState, type FormEvent } from "react";
import { FlaskConicalIcon } from "lucide-react";

import { coverageApi, type MatchResult } from "../lib/coverage";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";

function verdict(query: string, match: MatchResult): { title: string; body: string } {
  switch (match.result) {
    case "unique":
      return {
        title: `La reconoce como ${match.entries[0]}`,
        body: "Toma esa obra social y cita sus condiciones.",
      };
    case "several":
      return {
        title: "Puede ser más de una",
        body: `Le muestra una lista para que elija: ${match.entries.join(", ")} o «Ninguna de estas».`,
      };
    case "too_many":
      return {
        title: "Coincide con demasiadas",
        body: "Le pide que la precise (nombre y plan, como figura en la credencial).",
      };
    case "none":
      return {
        title: "No la encuentra",
        body: `Le dice que no encuentra «${query}» entre las que trabajan, le pide cómo figura en la credencial y le ofrece atenderse como particular.`,
      };
    default:
      return {
        title: "No pudo leer la lista",
        body: "Le pregunta al paciente o lo deriva a una persona.",
      };
  }
}

/** What the bot would do with an insurer written like this, against the list it reads now. */
export function CoverageProbe() {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<{ query: string; match: MatchResult } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = query.trim();
    if (!text) return;
    setBusy(true);
    setError(null);
    try {
      setResult({ query: text, match: await coverageApi.match(text) });
    } catch {
      setError("No se pudo probar. Intentá de nuevo.");
    } finally {
      setBusy(false);
    }
  };

  const shown = result ? verdict(result.query, result.match) : null;

  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button type="button" variant="outline" size="sm">
          <FlaskConicalIcon data-icon="inline-start" />
          Probar
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Probar una obra social</DialogTitle>
          <DialogDescription>Escribila como la diría un paciente o como viene en la orden.</DialogDescription>
        </DialogHeader>
        <form onSubmit={(event) => void submit(event)} className="flex items-end gap-2">
          <Field className="flex-1">
            <FieldLabel htmlFor="probe-query">Obra social</FieldLabel>
            <Input
              id="probe-query"
              name="q"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="OSDE 210"
              maxLength={200}
              autoComplete="off"
              required
            />
          </Field>
          <Button type="submit" disabled={busy}>
            Probar
          </Button>
        </form>
        <div aria-live="polite">
          {error ? <p className="text-sm text-destructive">{error}</p> : null}
          {shown ? (
            <Alert variant={result?.match.result === "none" ? "destructive" : "default"}>
              <AlertTitle>{shown.title}</AlertTitle>
              <AlertDescription>{shown.body}</AlertDescription>
            </Alert>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
