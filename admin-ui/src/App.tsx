import { useCallback, useEffect, useState } from "react";

import { login, logout, probeSession } from "./lib/api";
import { applyTheme, readTheme } from "./lib/theme";
import { Console } from "./components/Console";
import { LoginScreen } from "./components/LoginScreen";

type Gate = "checking" | "login" | "console";

export function App() {
  const [gate, setGate] = useState<Gate>("checking");

  useEffect(() => {
    applyTheme(readTheme());
    if (typeof Notification !== "undefined" && Notification.permission === "default") {
      void Notification.requestPermission();
    }
    let cancelled = false;
    void (async () => {
      try {
        await probeSession();
        if (!cancelled) setGate("console");
      } catch {
        if (!cancelled) setGate("login");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const enter = useCallback(async (username: string, password: string) => {
    await login(username, password);
    setGate("console");
  }, []);

  const leave = useCallback(() => {
    void logout();
    setGate("login");
  }, []);

  if (gate === "checking") {
    return (
      <div className="flex min-h-full items-center justify-center bg-[var(--bg)] text-sm text-[var(--text-muted)]">
        Abriendo la consola…
      </div>
    );
  }
  if (gate === "login") {
    return <LoginScreen onLogin={enter} />;
  }
  return <Console onLeave={leave} onSessionLost={leave} />;
}
