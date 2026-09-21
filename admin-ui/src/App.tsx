import { useCallback, useEffect, useState } from "react";

import { login, logout, probeSession } from "./lib/api";
import { applyTheme, readTheme } from "./lib/theme";
import { Console } from "./components/Console";
import { LoginScreen } from "./components/LoginScreen";
import { Skeleton } from "@/components/ui/skeleton";

type Gate = "checking" | "login" | "console";

export function App() {
  const [gate, setGate] = useState<Gate>("checking");

  useEffect(() => {
    applyTheme(readTheme());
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
      <div className="flex min-h-full flex-col items-center justify-center gap-3 bg-background">
        <Skeleton className="h-4 w-40" />
        <p className="text-sm text-muted-foreground">Abriendo la consola…</p>
      </div>
    );
  }
  if (gate === "login") {
    return <LoginScreen onLogin={enter} />;
  }
  return <Console onLeave={leave} onSessionLost={leave} />;
}
