import { useState, type FormEvent } from "react";

import { ApiError } from "../lib/types";

type Props = {
  onLive: (token: string) => Promise<void>;
  onDemo: () => void;
};

export function LoginScreen({ onLive, onDemo }: Props) {
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const value = token.trim();
    if (!value) {
      setError("Pegá el token de operador.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onLive(value);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setError("Ese token no entra. Revisá que sea el de staging.");
      } else {
        setError("No pude entrar. Si el API no está levantado, usá los datos de ejemplo.");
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
          <h1 className="mt-6 font-display text-6xl font-extrabold leading-[0.9] tracking-tight sm:text-7xl">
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
              <span className="text-[var(--accent)]">■</span> El token no viaja en el código
            </li>
          </ul>
        </div>

        <form
          onSubmit={submit}
          className="relative rounded-2xl border border-[var(--line)] bg-[var(--bg-raised)] p-8 shadow-[var(--shadow)]"
        >
          <div className="absolute left-0 top-8 h-10 w-[3px] bg-[var(--accent)]" />
          <h2 className="font-display text-2xl font-bold">Entrá a la consola</h2>
          <p className="mt-2 text-sm text-[var(--text-muted)]">
            Pegá el token de operador una vez. Queda en esta pestaña, nada más.
          </p>
          <label className="mt-6 block text-xs font-medium uppercase tracking-[0.16em] text-[var(--text-faint)]">
            ADMIN_API_TOKEN
          </label>
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={token}
            onChange={(event) => setToken(event.target.value)}
            placeholder="Bearer que vive en el environment"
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
          <button
            type="button"
            onClick={onDemo}
            className="mt-3 w-full rounded-lg border border-[var(--line-strong)] px-4 py-3 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
          >
            Probar con datos de ejemplo
          </button>
          <p className="mt-6 text-xs leading-relaxed text-[var(--text-faint)]">
            Staging. Retool sigue vivo hasta que esta consola cubra el flujo. Producción no tiene
            token: acá no entra.
          </p>
        </form>
      </div>
    </div>
  );
}
