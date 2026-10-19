import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  EllipsisIcon,
  KeyRoundIcon,
  PencilIcon,
  PlusIcon,
  ShieldIcon,
  ShieldOffIcon,
  Trash2Icon,
  UserRoundCheckIcon,
  UserRoundXIcon,
} from "lucide-react";

import { isAbortError } from "../lib/api";
import { createError, operatorsApi, USERNAME_PATTERN, type IssuedPassword, type OperatorAccount } from "../lib/operators";
import { roleLabel } from "../lib/profile";
import { ApiError } from "../lib/types";
import { IssuedPasswordDialog } from "./IssuedPasswordDialog";
import { SettingsPage } from "./SettingsLayout";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Field, FieldContent, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Props = { onSessionLost: () => void };

/** What the admin is about to do to an account; the dialogs open from it. */
type Pending =
  | { kind: "create" }
  | { kind: "rename"; account: OperatorAccount }
  | { kind: "reset"; account: OperatorAccount }
  | { kind: "disable"; account: OperatorAccount }
  | { kind: "role"; account: OperatorAccount }
  | { kind: "delete"; account: OperatorAccount };

function StatusBadge({ account }: { account: OperatorAccount }) {
  if (account.disabled) return <Badge variant="outline">Desactivado</Badge>;
  if (account.must_change_password) return <Badge variant="human">Contraseña temporal</Badge>;
  return <Badge variant="ok">Activo</Badge>;
}

/** «Usuarios» (ADR 0085): the laboratory's accounts; an admin creates operators, renews their password, deactivates them. */
export function OperatorsConfig({ onSessionLost }: Props) {
  const [rows, setRows] = useState<OperatorAccount[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [issued, setIssued] = useState<IssuedPassword | null>(null);
  const [actionFailed, setActionFailed] = useState<string | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setRows((await operatorsApi.list(signal)).rows);
        setLoadFailed(false);
      } catch (err) {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.status === 403) {
          onSessionLost();
          return;
        }
        setLoadFailed(true);
      }
    },
    [onSessionLost],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const act = async (action: () => Promise<unknown>) => {
    setActionFailed(null);
    try {
      await action();
    } catch (err) {
      setActionFailed(
        err instanceof ApiError && err.message === "has_history"
          ? "Esa cuenta ya tiene actividad registrada: no se puede eliminar. Desactivala."
          : "No se pudo hacer el cambio. Intentá de nuevo.",
      );
    }
    await load();
  };

  return (
    <SettingsPage
      title="Usuarios"
      description="Quiénes entran a la consola de este laboratorio. Cada cuenta entra con su usuario y una contraseña temporal que cambia al primer ingreso. Los administradores además editan la configuración y las cuentas."
      actions={
        <Button type="button" size="sm" onClick={() => setPending({ kind: "create" })}>
          <PlusIcon data-icon="inline-start" />
          Nueva cuenta
        </Button>
      }
    >
      {loadFailed ? <p className="text-sm text-destructive">No se pudieron cargar los usuarios.</p> : null}
      {actionFailed ? (
        <p role="alert" className="text-sm text-destructive">
          {actionFailed}
        </p>
      ) : null}
      {rows === null && !loadFailed ? (
        <div className="grid gap-2">
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      ) : null}

      {rows ? (
        <section className="grid grid-cols-[minmax(0,1fr)]" aria-label="Usuarios">
          <div className="overflow-x-auto rounded-lg border bg-card">
            <Table>
              <TableHeader className="bg-muted/40">
                <TableRow>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Nombre</TableHead>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Usuario</TableHead>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Rol</TableHead>
                  <TableHead className="px-3.5 text-xs text-muted-foreground">Estado</TableHead>
                  <TableHead className="w-12">
                    <span className="sr-only">Acciones</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((account) => (
                  <TableRow key={account.id} className={account.disabled ? "text-muted-foreground" : undefined}>
                    <TableCell className="px-3.5 font-medium">
                      {account.display_name}
                      {account.is_me ? <span className="ml-2 text-xs font-normal text-muted-foreground">(vos)</span> : null}
                    </TableCell>
                    <TableCell className="px-3.5 font-mono text-xs">{account.username}</TableCell>
                    <TableCell className="px-3.5">{roleLabel(account.role)}</TableCell>
                    <TableCell className="px-3.5">
                      <StatusBadge account={account} />
                    </TableCell>
                    <TableCell className="py-1">
                      {!account.is_me ? (
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              aria-label={`Acciones para ${account.display_name}`}
                            >
                              <EllipsisIcon />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end" className="w-56">
                            <DropdownMenuItem onSelect={() => setPending({ kind: "rename", account })}>
                              <PencilIcon />
                              Cambiar nombre
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              disabled={account.disabled}
                              onSelect={() => setPending({ kind: "reset", account })}
                            >
                              <KeyRoundIcon />
                              Nueva contraseña temporal
                            </DropdownMenuItem>
                            <DropdownMenuItem onSelect={() => setPending({ kind: "role", account })}>
                              {account.role === "admin" ? <ShieldOffIcon /> : <ShieldIcon />}
                              {account.role === "admin" ? "Quitar administrador" : "Hacer administrador"}
                            </DropdownMenuItem>
                            <DropdownMenuSeparator />
                            {account.disabled ? (
                              <DropdownMenuItem
                                onSelect={() => void act(() => operatorsApi.update(account.id, { disabled: false }))}
                              >
                                <UserRoundCheckIcon />
                                Reactivar
                              </DropdownMenuItem>
                            ) : (
                              <DropdownMenuItem
                                variant="destructive"
                                onSelect={() => setPending({ kind: "disable", account })}
                              >
                                <UserRoundXIcon />
                                Desactivar
                              </DropdownMenuItem>
                            )}
                            {account.deletable ? (
                              <DropdownMenuItem
                                variant="destructive"
                                onSelect={() => setPending({ kind: "delete", account })}
                              >
                                <Trash2Icon />
                                Eliminar
                              </DropdownMenuItem>
                            ) : null}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      ) : null}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      ) : null}

      <CreateDialog
        open={pending?.kind === "create"}
        onClose={() => setPending(null)}
        onCreated={(result) => {
          setPending(null);
          setIssued(result);
          void load();
        }}
      />
      <RenameDialog
        account={pending?.kind === "rename" ? pending.account : null}
        onClose={() => setPending(null)}
        onRenamed={() => {
          setPending(null);
          void load();
        }}
      />

      <AlertDialog open={pending?.kind === "reset"} onOpenChange={(open) => (open ? null : setPending(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Nueva contraseña temporal?</AlertDialogTitle>
            <AlertDialogDescription>
              {pending?.kind === "reset" ? pending.account.display_name : ""} deja de poder entrar con la actual y se
              le cierran las sesiones abiertas. Al entrar con la temporal elige una nueva.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (pending?.kind !== "reset") return;
                const { id } = pending.account;
                setPending(null);
                void act(async () => setIssued(await operatorsApi.resetPassword(id)));
              }}
            >
              Generar contraseña
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={pending?.kind === "disable"} onOpenChange={(open) => (open ? null : setPending(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              ¿Desactivar a {pending?.kind === "disable" ? pending.account.display_name : ""}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              No va a poder entrar y su sesión abierta se cierra. Las conversaciones que tenía tomadas pasan a «Necesita
              persona». Lo que hizo queda registrado a su nombre. Se puede reactivar.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (pending?.kind !== "disable") return;
                const { id } = pending.account;
                setPending(null);
                void act(() => operatorsApi.update(id, { disabled: true }));
              }}
            >
              Desactivar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={pending?.kind === "delete"} onOpenChange={(open) => (open ? null : setPending(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              ¿Eliminar la cuenta de {pending?.kind === "delete" ? pending.account.display_name : ""}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              Todavía no hizo nada en la consola, así que se puede borrar del todo. No se puede deshacer. Las cuentas
              con actividad solo se desactivan, para que lo que hicieron siga a su nombre.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (pending?.kind !== "delete") return;
                const { id } = pending.account;
                setPending(null);
                void act(() => operatorsApi.remove(id));
              }}
            >
              Eliminar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <RoleDialog
        account={pending?.kind === "role" ? pending.account : null}
        onClose={() => setPending(null)}
        onConfirm={(account) => {
          setPending(null);
          void act(() => operatorsApi.update(account.id, { role: account.role === "admin" ? "operator" : "admin" }));
        }}
      />

      <IssuedPasswordDialog issued={issued} onClose={() => setIssued(null)} />
    </SettingsPage>
  );
}

type CreateProps = { open: boolean; onClose: () => void; onCreated: (issued: IssuedPassword) => void };

type RoleProps = {
  account: OperatorAccount | null;
  onClose: () => void;
  onConfirm: (account: OperatorAccount) => void;
};

/** Grant or take away admin (ADR 0085): what it lets the account do, before it changes. */
function RoleDialog({ account, onClose, onConfirm }: RoleProps) {
  const granting = account?.role !== "admin";
  return (
    <AlertDialog open={account !== null} onOpenChange={(open) => (open ? null : onClose())}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {granting
              ? `¿Hacer administrador a ${account?.display_name}?`
              : `¿Quitarle el rol de administrador a ${account?.display_name}?`}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {granting
              ? "Va a poder editar la configuración del laboratorio (obras sociales, prácticas, sinónimos) y administrar las cuentas, incluida la tuya."
              : "Sigue atendiendo conversaciones, pero deja de poder editar la configuración y las cuentas."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancelar</AlertDialogCancel>
          <AlertDialogAction
            variant={granting ? "default" : "destructive"}
            onClick={() => (account ? onConfirm(account) : null)}
          >
            {granting ? "Hacer administrador" : "Quitar administrador"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function CreateDialog({ open, onClose, onCreated }: CreateProps) {
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [admin, setAdmin] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!name.trim() || !username.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const result = await operatorsApi.create(username.trim(), name.trim(), admin ? "admin" : "operator");
      setName("");
      setUsername("");
      setAdmin(false);
      onCreated(result);
    } catch (err) {
      setError(createError(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (next) return;
        setError(null);
        onClose();
      }}
    >
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(event) => void submit(event)} className="grid gap-5">
          <DialogHeader>
            <DialogTitle>Nueva cuenta</DialogTitle>
            <DialogDescription>Al crearlo te mostramos una contraseña temporal para pasarle.</DialogDescription>
          </DialogHeader>
          <FieldGroup className="gap-4">
            <Field>
              <FieldLabel htmlFor="operator-name">Nombre visible</FieldLabel>
              <Input
                id="operator-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Por ejemplo «Ana López»"
                autoComplete="off"
                maxLength={128}
                required
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="operator-username">Usuario</FieldLabel>
              <Input
                id="operator-username"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                placeholder="ana.lopez"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                pattern={USERNAME_PATTERN}
                maxLength={64}
                required
              />
              <FieldDescription>Con el que entra. No se puede cambiar después.</FieldDescription>
            </Field>
            <Field orientation="horizontal">
              <Checkbox id="operator-admin" checked={admin} onCheckedChange={(value) => setAdmin(value === true)} />
              <FieldContent>
                <FieldLabel htmlFor="operator-admin" className="font-normal">
                  Administrador
                </FieldLabel>
                <FieldDescription>Además edita la configuración del laboratorio y administra las cuentas.</FieldDescription>
              </FieldContent>
            </Field>
          </FieldGroup>
          {error ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancelar
              </Button>
            </DialogClose>
            <Button type="submit" disabled={saving}>
              {saving ? <Spinner data-icon="inline-start" aria-hidden /> : null}
              Crear
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

type RenameProps = { account: OperatorAccount | null; onClose: () => void; onRenamed: () => void };

function RenameDialog({ account, onClose, onRenamed }: RenameProps) {
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);

  // Start from the account's current name each time the dialog opens for one.
  const [shownFor, setShownFor] = useState<string | null>(null);
  if (account && account.id !== shownFor) {
    setShownFor(account.id);
    setName(account.display_name);
    setFailed(false);
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!account || !name.trim()) return;
    setSaving(true);
    setFailed(false);
    try {
      await operatorsApi.update(account.id, { display_name: name.trim() });
      setShownFor(null);
      onRenamed();
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      open={account !== null}
      onOpenChange={(next) => {
        if (next) return;
        setShownFor(null);
        onClose();
      }}
    >
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(event) => void submit(event)} className="grid gap-5">
          <DialogHeader>
            <DialogTitle>Cambiar nombre</DialogTitle>
            <DialogDescription>Es como lo ven sus compañeros en la consola.</DialogDescription>
          </DialogHeader>
          <Field>
            <FieldLabel htmlFor="operator-rename">Nombre visible</FieldLabel>
            <Input
              id="operator-rename"
              value={name}
              onChange={(event) => setName(event.target.value)}
              autoComplete="off"
              maxLength={128}
              required
            />
          </Field>
          {failed ? (
            <p role="alert" className="text-sm text-destructive">
              No se pudo guardar el nombre.
            </p>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancelar
              </Button>
            </DialogClose>
            <Button type="submit" disabled={saving}>
              {saving ? <Spinner data-icon="inline-start" aria-hidden /> : null}
              Guardar
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
