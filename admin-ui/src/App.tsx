import { useCallback, useEffect, useState } from "react";

import { login, logout, probeSession } from "./lib/api";
import { applyTheme, readTheme } from "./lib/theme";
import { ChangePasswordScreen } from "./components/ChangePasswordScreen";
import { Console } from "./components/Console";
import { LoginScreen } from "./components/LoginScreen";
import { Skeleton } from "@/components/ui/skeleton";

// «password»: an admin-issued temporary password to replace before the console opens (ADR 0085).
type Gate = "checking" | "login" | "password" | "console";

export function App() {
  const [gate, setGate] = useState<Gate>("checking");
  const [username, setUsername] = useState("");

  useEffect(() => {
    applyTheme(readTheme());
    let cancelled = false;
    void (async () => {
      try {
        const session = await probeSession();
        if (cancelled) return;
        setUsername(session.username ?? "");
        setGate(session.must_change_password ? "password" : "console");
      } catch {
        if (!cancelled) setGate("login");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const enter = useCallback(async (username: string, password: string) => {
    const result = await login(username, password);
    setUsername(username);
    setGate(result.must_change_password ? "password" : "console");
  }, []);

  // A lost session keeps the page: the same person logs back in where they were.
  const lost = useCallback(() => {
    void logout();
    setGate("login");
  }, []);

  // «Salir» forgets the page too: whoever logs in next starts at the conversations,
  // not on the previous person's screen (an admin's «Usuarios», say).
  const leave = useCallback(() => {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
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
  if (gate === "password") {
    return <ChangePasswordScreen username={username} onChanged={() => setGate("console")} onLeave={leave} />;
  }
  return <Console onLeave={leave} onSessionLost={lost} />;
}
