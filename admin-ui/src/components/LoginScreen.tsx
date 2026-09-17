import { useState, type FormEvent } from "react";

import { persistTheme, readTheme, type Theme } from "../lib/theme";
import { ApiError } from "../lib/types";
import { EyeIcon, EyeOffIcon } from "./icons";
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
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const user = username.trim();
    if (!user || !password) {
      setError("Completá usuario y contraseña.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onLogin(user, password);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setError("Usuario o contraseña no válidos.");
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
    <div className="relative min-h-full overflow-hidden bg-[var(--bg)] text-[var(--text)]">
      <div className="absolute right-4 top-4 z-10">
        <ThemeToggle theme={theme} onToggle={toggleTheme} />
      </div>
      <div className="pointer-events-none absolute inset-0 grain opacity-[0.07]" />
      <div className="pointer-events-none absolute -left-24 top-0 h-[480px] w-[480px] rounded-full bg-[var(--accent)] opacity-[0.07] blur-3xl" />
      <div className="relative mx-auto grid min-h-full max-w-6xl items-center gap-16 px-8 py-16 lg:grid-cols-[1.15fr_0.85fr]">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.28em] text-[var(--text-muted)]">
            Laboratorio · WhatsApp
          </p>
          <h1 className="mt-6 font-sans text-6xl font-semibold leading-[1.05] tracking-tight sm:text-7xl">
            Labo
            <span className="block text-[var(--text-muted)]">Consola</span>
          </h1>
          <p className="mt-8 max-w-md text-lg text-[var(--text-muted)]">
            La cola, el hilo y la orden, de frente. Quien espera una persona se ve. Quien hay que
            cargar a mano, también — y no se parecen.
          </p>
          <ul className="mt-10 space-y-3 font-mono text-xs text-[var(--text-faint)]">
            <li className="flex gap-3">
              <span className="text-[var(--human)]">●</span> Derivada: hablarle al paciente
            </li>
            <li className="flex gap-3">
              <span className="text-[var(--fail)]">◆</span> LabWin falló: cargar el alta a mano
            </li>
            <li className="flex gap-3">
              <span className="text-[var(--accent)]">■</span> La sesión queda en una cookie, no en
              el navegador
            </li>
          </ul>
        </div>

        <form
          onSubmit={submit}
          className="relative rounded-2xl border border-[var(--line)] bg-[var(--bg-raised)] p-8 shadow-[var(--shadow)]"
        >
          <div className="absolute left-0 top-8 h-10 w-[3px] bg-[var(--accent)]" />
          <h2 className="font-sans text-2xl font-semibold">Entrá a la consola</h2>
          <p className="mt-2 text-sm text-[var(--text-muted)]">
            Usuario y contraseña del laboratorio. No se guardan en esta pantalla.
          </p>
          <label
            htmlFor="admin-username"
            className="mt-6 block text-xs font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]"
          >
            Usuario
          </label>
          <input
            id="admin-username"
            type="text"
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            required
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? "login-error" : undefined}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            className="mt-2 w-full rounded-lg border border-[var(--line-strong)] bg-[var(--bg)] px-3 py-3 outline-none ring-[var(--accent)] placeholder:text-[var(--text-faint)] focus:ring-2"
          />
          <label
            htmlFor="current-password"
            className="mt-4 block text-xs font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]"
          >
            Contraseña
          </label>
          <div className="relative mt-2">
            <input
              id="current-password"
              type={showPassword ? "text" : "password"}
              name="password"
              autoComplete="current-password"
              required
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? "login-error" : undefined}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="w-full rounded-lg border border-[var(--line-strong)] bg-[var(--bg)] px-3 py-3 pr-12 outline-none ring-[var(--accent)] placeholder:text-[var(--text-faint)] focus:ring-2"
            />
            <button
              type="button"
              onClick={() => setShowPassword((visible) => !visible)}
              aria-pressed={showPassword}
              aria-label={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
              title={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
            >
              {showPassword ? <EyeOffIcon /> : <EyeIcon />}
            </button>
          </div>
          {error ? (
            <p id="login-error" role="alert" className="mt-3 text-sm text-[var(--fail)]">
              {error}
            </p>
          ) : null}
          <button
            type="submit"
            disabled={busy}
            className="mt-6 w-full rounded-lg bg-[var(--accent)] px-4 py-3 font-semibold text-[var(--accent-fg)] disabled:opacity-60"
          >
            {busy ? "Entrando…" : "Entrar"}
          </button>
        </form>
      </div>
    </div>
  );
}
