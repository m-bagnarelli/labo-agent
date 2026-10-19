import { useEffect, useState, type FormEvent } from "react";
import { CheckIcon, CircleAlertIcon } from "lucide-react";

import { isAbortError } from "../lib/api";
import { profileApi, roleLabel, type Profile as ProfileData } from "../lib/profile";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { PasswordForm } from "./PasswordForm";
import { SettingsPage } from "./SettingsLayout";

const SINCE = new Intl.DateTimeFormat("es-AR", { day: "numeric", month: "long", year: "numeric" });

type Props = {
  onSessionLost: () => void;
  /** The header shows the display name: it follows a rename here. */
  onRenamed: (displayName: string) => void;
};

/** «Mi perfil» (ADR 0085): every operator's own data, name and password. */
export function Profile({ onSessionLost, onRenamed }: Props) {
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [failed, setFailed] = useState(false);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [nameError, setNameError] = useState(false);
  const [nameSaved, setNameSaved] = useState(false);
  const [passwordSaved, setPasswordSaved] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    profileApi.get(controller.signal).then(
      (loaded) => {
        setProfile(loaded);
        setName(loaded.display_name);
      },
      (err) => {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.status === 403) onSessionLost();
        else setFailed(true);
      },
    );
    return () => controller.abort();
  }, [onSessionLost]);

  const rename = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || !profile || trimmed === profile.display_name) return;
    setSaving(true);
    setNameError(false);
    setNameSaved(false);
    try {
      const saved = await profileApi.rename(trimmed);
      setProfile(saved);
      setName(saved.display_name);
      setNameSaved(true);
      onRenamed(saved.display_name);
    } catch {
      setNameError(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <SettingsPage title="Mi perfil" description="Tus datos en el portal del laboratorio.">
      {failed ? (
        <Alert variant="destructive">
          <CircleAlertIcon />
          <AlertDescription>No se pudo cargar tu perfil. Probá de nuevo en un rato.</AlertDescription>
        </Alert>
      ) : null}
      {!profile && !failed ? <Skeleton className="h-40 w-full max-w-2xl" /> : null}
      {profile ? (
        <div className="grid max-w-2xl gap-5">
          <Card>
            <CardHeader>
              <CardTitle>Cuenta</CardTitle>
            </CardHeader>
            <CardContent className="grid gap-6">
              <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Usuario</dt>
                <dd className="truncate font-mono">{profile.username}</dd>
                <dt className="text-muted-foreground">Laboratorio</dt>
                <dd className="truncate">{profile.tenant_display_name}</dd>
                <dt className="text-muted-foreground">Rol</dt>
                <dd>{roleLabel(profile.role)}</dd>
                <dt className="text-muted-foreground">Desde</dt>
                <dd>{SINCE.format(new Date(profile.created_at))}</dd>
              </dl>
              <form onSubmit={rename} className="grid gap-3">
                <Field data-invalid={nameError || undefined}>
                  <FieldLabel htmlFor="profile-display-name">Nombre visible</FieldLabel>
                  <Input
                    id="profile-display-name"
                    name="name"
                    autoComplete="name"
                    maxLength={128}
                    required
                    value={name}
                    aria-invalid={nameError || undefined}
                    onChange={(event) => {
                      setName(event.target.value);
                      setNameSaved(false);
                    }}
                  />
                  <FieldDescription>
                    {nameError ? "No se pudo guardar el nombre." : "Es como te ven tus compañeros en la consola."}
                  </FieldDescription>
                </Field>
                <div className="flex items-center gap-3">
                  <Button
                    type="submit"
                    variant="outline"
                    disabled={saving || !name.trim() || name.trim() === profile.display_name}
                  >
                    {saving ? <Spinner data-icon="inline-start" aria-hidden /> : null}
                    Guardar nombre
                  </Button>
                  {nameSaved ? (
                    <span role="status" className="flex items-center gap-1.5 text-sm text-muted-foreground">
                      <CheckIcon className="size-4" aria-hidden />
                      Guardado
                    </span>
                  ) : null}
                </div>
              </form>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Contraseña</CardTitle>
              <CardDescription>Al cambiarla se cierran tus otras sesiones abiertas.</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4">
              <PasswordForm
                username={profile.username}
                submitLabel="Cambiar contraseña"
                onChanged={(saved) => {
                  setProfile(saved);
                  setPasswordSaved(true);
                }}
              />
              {passwordSaved ? (
                <p role="status" className="flex items-center gap-1.5 text-sm text-muted-foreground">
                  <CheckIcon className="size-4" aria-hidden />
                  Contraseña cambiada.
                </p>
              ) : null}
            </CardContent>
          </Card>
        </div>
      ) : null}
    </SettingsPage>
  );
}
