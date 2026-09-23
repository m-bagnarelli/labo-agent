import { useState, type FormEvent } from "react";
import { CircleAlertIcon, EyeIcon, EyeOffIcon, FlaskConicalIcon } from "lucide-react";

import { persistTheme, readTheme, type Theme } from "../lib/theme";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { LoginPreview } from "./LoginPreview";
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
      if (err instanceof ApiError && err.status === 403) {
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
    <div className="grid min-h-full bg-background text-foreground lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <div className="flex flex-col gap-6 p-6 md:p-10">
        <header className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <FlaskConicalIcon className="size-4.5" aria-hidden />
            </span>
            <span className="font-heading text-base font-semibold tracking-tight">Labo</span>
            <span className="text-sm text-muted-foreground">Consola</span>
          </div>
          <ThemeToggle theme={theme} onToggle={toggleTheme} />
        </header>

        <main className="flex flex-1 items-center justify-center">
          <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-8">
            <div className="flex flex-col gap-2">
              <h1 className="font-heading text-2xl font-semibold tracking-tight">Entrá a la consola</h1>
              <p className="text-sm text-balance text-muted-foreground">
                Usá el usuario y la contraseña que te dio el laboratorio.
              </p>
            </div>
            <FieldGroup>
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
                  className="h-10"
                />
              </Field>
              <Field data-invalid={invalidPassword || undefined}>
                <FieldLabel htmlFor="current-password">Contraseña</FieldLabel>
                <InputGroup className="h-10">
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
                      aria-pressed={showPassword}
                      aria-label={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
                      title={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
                      onClick={() => setShowPassword((visible) => !visible)}
                    >
                      {showPassword ? (
                        <EyeOffIcon data-icon="inline-start" />
                      ) : (
                        <EyeIcon data-icon="inline-start" />
                      )}
                    </InputGroupButton>
                  </InputGroupAddon>
                </InputGroup>
              </Field>
              {error ? (
                <Alert variant="destructive">
                  <CircleAlertIcon />
                  <AlertTitle>No se pudo entrar</AlertTitle>
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              ) : null}
              <Button type="submit" size="lg" disabled={busy} className="h-10 w-full">
                {busy ? <Spinner data-icon="inline-start" aria-hidden /> : null}
                {busy ? "Entrando…" : "Entrar"}
              </Button>
            </FieldGroup>
            <p className="text-center text-xs text-balance text-muted-foreground">
              ¿No podés entrar? Pedile acceso a quien administra la consola del laboratorio.
            </p>
          </form>
        </main>
      </div>

      <LoginPreview />
    </div>
  );
}
