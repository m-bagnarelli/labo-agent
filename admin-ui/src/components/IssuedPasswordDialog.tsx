import { useState } from "react";
import { CheckIcon, CopyIcon } from "lucide-react";

import type { IssuedPassword } from "../lib/operators";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

type Props = { issued: IssuedPassword | null; onClose: () => void };

/** The temporary password, once: the server keeps only its hash. */
export function IssuedPasswordDialog({ issued, onClose }: Props) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.temporary_password);
      setCopied(true);
    } catch {
      // No clipboard permission: the password is on screen to copy by hand.
    }
  };

  return (
    <Dialog
      open={issued !== null}
      onOpenChange={(open) => {
        if (open) return;
        setCopied(false);
        onClose();
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Contraseña temporal</DialogTitle>
          <DialogDescription>
            Pasásela a {issued?.operator.display_name}. Va a tener que cambiarla al entrar. No se vuelve a mostrar.
          </DialogDescription>
        </DialogHeader>
        {issued ? (
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-6 gap-y-3 text-sm">
            <dt className="text-muted-foreground">Usuario</dt>
            <dd className="truncate font-mono">{issued.operator.username}</dd>
            <dt className="text-muted-foreground">Contraseña</dt>
            <dd className="flex min-w-0 items-center gap-2">
              <code className="truncate rounded-md border bg-muted/40 px-2 py-1 font-mono text-base tracking-wide select-all">
                {issued.temporary_password}
              </code>
              <Button type="button" variant="outline" size="sm" onClick={() => void copy()}>
                {copied ? <CheckIcon data-icon="inline-start" /> : <CopyIcon data-icon="inline-start" />}
                {copied ? "Copiada" : "Copiar"}
              </Button>
            </dd>
          </dl>
        ) : null}
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button">Listo</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
