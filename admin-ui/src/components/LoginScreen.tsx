import { useState, type FormEvent } from "react";
import { EyeIcon, EyeOffIcon } from "lucide-react";

import { persistTheme, readTheme, type Theme } from "../lib/theme";
import { ApiError } from "../lib/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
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
    <div className="relative min-h-full overflow-hidden bg-background text-foreground">
      <div
        aria-hidden
        className="pointer-events-none absolute -left-24 top-0 size-120 rounded-full bg-primary opacity-[0.07] blur-3xl"
      />
      <div className="absolute right-4 top-4 z-10">
        <ThemeToggle theme={theme} onToggle={toggleTheme} />
      </div>
      <div className="relative mx-auto grid min-h-full max-w-6xl items-center gap-16 px-8 py-16 lg:grid-cols-[1.15fr_0.85fr]">
        <div>
          <p className="text-xs text-muted-foreground">Laboratorio · WhatsApp</p>
          <h1 className="mt-6 font-heading text-6xl font-semibold leading-[1.05] tracking-tight sm:text-7xl">
            Labo
            <span className="block text-muted-foreground">Consola</span>
          </h1>
          <p className="mt-8 max-w-md text-lg text-muted-foreground">
            Conversaciones de WhatsApp del laboratorio, el chat con el paciente y los datos de cada
            orden.
          </p>
          <ul className="mt-10 flex flex-col gap-3 font-mono text-xs text-muted-foreground">
            <li className="flex gap-3">
              <span>○</span> En curso: la atención sigue por WhatsApp
            </li>
            <li className="flex gap-3">
              <span className="text-ok">●</span> Confirmada: la orden quedó registrada
            </li>
            <li className="flex gap-3">
              <span className="text-human">●</span> Derivada: hay que responderle al paciente
            </li>
            <li className="flex gap-3">
              <span className="text-destructive">◆</span> Alta a mano: hay que registrarla en el
              sistema
            </li>
          </ul>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Entrá a la consola</CardTitle>
            <CardDescription>Usuario y contraseña del laboratorio.</CardDescription>
          </CardHeader>
          <CardContent>
            <form id="login-form" onSubmit={submit}>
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
                    required
                    aria-invalid={invalidUser || undefined}
                    value={username}
                    onChange={(event) => setUsername(event.target.value)}
                  />
                </Field>
                <Field data-invalid={invalidPassword || undefined}>
                  <FieldLabel htmlFor="current-password">Contraseña</FieldLabel>
                  <InputGroup>
                    <InputGroupInput
                      id="current-password"
                      type={showPassword ? "text" : "password"}
                      name="password"
                      autoComplete="current-password"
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
                    <AlertTitle>No se pudo entrar</AlertTitle>
                    <AlertDescription>{error}</AlertDescription>
                  </Alert>
                ) : null}
              </FieldGroup>
            </form>
          </CardContent>
          <CardFooter>
            <Button type="submit" form="login-form" disabled={busy} className="w-full">
              {busy ? <Spinner data-icon="inline-start" aria-hidden /> : null}
              {busy ? "Entrando…" : "Entrar"}
            </Button>
          </CardFooter>
        </Card>
      </div>
    </div>
  );
}
