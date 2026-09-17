import { useEffect, useState } from "react";

import { clearSession, persistDemoMode, persistLiveToken, readSession, verifyToken } from "./lib/api";
import { applyTheme, readTheme } from "./lib/theme";
import { Console } from "./components/Console";
import { LoginScreen } from "./components/LoginScreen";

type Gate = { mode: "demo" | "live"; token: string | null } | null;

export function App() {
  const [session, setSession] = useState<Gate>(() => {
    const stored = readSession();
    if (stored.mode === "demo") return { mode: "demo", token: null };
    if (stored.token) return { mode: "live", token: stored.token };
    return null;
  });

  useEffect(() => {
    applyTheme(readTheme());
    if (typeof Notification !== "undefined" && Notification.permission === "default") {
      void Notification.requestPermission();
    }
  }, []);

  const enterLive = async (token: string) => {
    await verifyToken(token);
    persistLiveToken(token);
    setSession({ mode: "live", token });
  };

  const enterDemo = () => {
    persistDemoMode();
    setSession({ mode: "demo", token: null });
  };

  const leave = () => {
    clearSession();
    setSession(null);
  };

  if (!session) {
    return <LoginScreen onLive={enterLive} onDemo={enterDemo} />;
  }
  return <Console mode={session.mode} token={session.token} onLeave={leave} />;
}
