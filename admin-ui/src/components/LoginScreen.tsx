import { useEffect, useState, type FormEvent } from "react";
import { CircleAlertIcon, EyeIcon, EyeOffIcon } from "lucide-react";

import { getPortal, setPortalTitle } from "../lib/api";
import { persistTheme, readTheme, type Theme } from "../lib/theme";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Spinner } from "@/components/ui/spinner";
import { LabLogo } from "./LabLogo";
import { ThemeToggle } from "./ThemeToggle";

type Props = {
  onLogin: (username: string, password: string) => Promise<void>;
};

export function LoginScreen({ onLogin }: Props) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const [error, setError] = useState<string | null>(null);
  const [invalidUser, setInvalidUser] = useState(false);
  const [invalidPassword, setInvalidPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  // The lab's name for this host (ADR 0084); none until it answers, so no other name flashes first.
  const [portalName, setPortalName] = useState<string | null>(null);
  const [portalLogo, setPortalLogo] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getPortal().then(
      (portal) => {
        if (cancelled) return;
        setPortalName(portal.name);
        setPortalLogo(portal.logo ?? null);
        setPortalTitle(portal.name);
      },
      () => {},
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const user = username.trim();
    if (!user || !password) {
      setError("Completá usuario y contraseña.");
      setInvalidUser(!user);
      setInvalidPassword(!password);
      return;
    }
    setBusy(true);
    setError(null);
    setInvalidUser(false);
    setInvalidPassword(false);
    try {
      await onLogin(user, password);
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        // Throttled after repeated failures (ADR 0087); frees itself.
        setError("Demasiados intentos. Esperá unos minutos y probá de nuevo.");
      } else if (err instanceof ApiError && err.status === 403) {
        setError("Usuario o contraseña no válidos.");
        setInvalidUser(true);
        setInvalidPassword(true);
      } else {
        setError("No pude entrar. Probá de nuevo en un rato.");
      }
    } finally {
      setBusy(false);
    }
  };

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    persistTheme(next);
  };

  return (
    <div className="flex min-h-full flex-col bg-background text-foreground">
      <header className="flex items-center justify-between gap-4 px-6 py-5 sm:px-8">
        <div className="flex min-w-0 items-center gap-3">
          {portalName ? (
            <>
              <LabLogo path={portalLogo} className="size-8" />
              <span className="truncate font-heading text-base font-semibold tracking-tight">{portalName}</span>
              <span aria-hidden className="h-4 w-px shrink-0 bg-border" />
            </>
          ) : null}
          <span className="text-sm text-muted-foreground">Portal del laboratorio</span>
        </div>
        <ThemeToggle theme={theme} onToggle={toggleTheme} />
      </header>

      <main className="flex flex-1 items-center justify-center px-4 pt-6 pb-16">
        <div className="flex w-full max-w-100 flex-col gap-4">
          <Card className="gap-6 px-2 py-8 shadow-[0_1px_2px_rgb(20_18_12/0.04),0_12px_32px_-16px_rgb(20_18_12/0.12)]">
            <CardHeader>
              <CardTitle>
                <h1 className="font-heading text-xl font-semibold tracking-tight">Ingresar al portal</h1>
              </CardTitle>
              <CardDescription>Acceso para el personal del laboratorio.</CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={submit}>
                <FieldGroup className="gap-6">
                  <FieldGroup className="gap-4">
                    <Field data-invalid={invalidUser || undefined}>
                      <FieldLabel htmlFor="admin-username">Usuario</FieldLabel>
                      <Input
                        id="admin-username"
                        type="text"
                        name="username"
                        autoComplete="username"
                        autoCapitalize="none"
                        spellCheck={false}
                        enterKeyHint="next"
                        required
                        aria-invalid={invalidUser || undefined}
                        value={username}
                        onChange={(event) => setUsername(event.target.value)}
                        className="h-9.5"
                      />
                    </Field>
                    <Field data-invalid={invalidPassword || undefined}>
                      <FieldLabel htmlFor="current-password">Contraseña</FieldLabel>
                      <InputGroup className="h-9.5">
                        <InputGroupInput
                          id="current-password"
                          type={showPassword ? "text" : "password"}
                          name="password"
                          autoComplete="current-password"
                          enterKeyHint="go"
                          required
                          aria-invalid={invalidPassword || undefined}
                          value={password}
                          onChange={(event) => setPassword(event.target.value)}
                        />
                        <InputGroupAddon align="inline-end">
                          <InputGroupButton
                            size="icon-xs"
                            aria-label={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
                            aria-pressed={showPassword}
                            aria-controls="current-password"
                            onClick={() => setShowPassword((visible) => !visible)}
                          >
                            {showPassword ? <EyeOffIcon /> : <EyeIcon />}
                          </InputGroupButton>
                        </InputGroupAddon>
                      </InputGroup>
                    </Field>
                  </FieldGroup>
                  {error ? (
                    <Alert variant="destructive">
                      <CircleAlertIcon />
                      <AlertTitle>No se pudo ingresar</AlertTitle>
                      <AlertDescription>{error}</AlertDescription>
                    </Alert>
                  ) : null}
                  <Button type="submit" disabled={busy} className="h-9.5 w-full">
                    {busy ? <Spinner data-icon="inline-start" aria-hidden /> : null}
                    {busy ? "Ingresando…" : "Ingresar"}
                  </Button>
                </FieldGroup>
              </form>
            </CardContent>
          </Card>
          <p className="px-2 text-center text-xs text-balance text-muted-foreground">
            ¿No podés entrar? Pedile acceso a quien administra el portal en tu laboratorio.
          </p>
        </div>
      </main>

      <footer className="border-t px-6 py-5 text-xs text-muted-foreground sm:px-8">
        Acceso exclusivo para el personal autorizado.
      </footer>
    </div>
  );
}
