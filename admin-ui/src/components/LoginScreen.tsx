import { useState, type FormEvent } from "react";

import { ApiError } from "../lib/types";

type Props = {
  onLogin: (username: string, password: string) => Promise<void>;
};

export function LoginScreen({ onLogin }: Props) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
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

  return (
    <div className="relative min-h-full overflow-hidden bg-[var(--bg)] text-[var(--text)]">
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
          <label className="mt-6 block text-xs font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]">
            Usuario
          </label>
          <input
            type="text"
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            className="mt-2 w-full rounded-lg border border-[var(--line-strong)] bg-[var(--bg)] px-3 py-3 outline-none ring-[var(--accent)] placeholder:text-[var(--text-faint)] focus:ring-2"
          />
          <label className="mt-4 block text-xs font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]">
            Contraseña
          </label>
          <input
            type="password"
            name="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className="mt-2 w-full rounded-lg border border-[var(--line-strong)] bg-[var(--bg)] px-3 py-3 outline-none ring-[var(--accent)] placeholder:text-[var(--text-faint)] focus:ring-2"
          />
          {error ? <p className="mt-3 text-sm text-[var(--fail)]">{error}</p> : null}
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
