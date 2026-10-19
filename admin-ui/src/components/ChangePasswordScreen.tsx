import { useState } from "react";

import { persistTheme, readTheme, type Theme } from "../lib/theme";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PasswordForm } from "./PasswordForm";
import { ThemeToggle } from "./ThemeToggle";

type Props = {
  username: string;
  onChanged: () => void;
  onLeave: () => void;
};

/** An admin gave this account a temporary password: the console opens once the operator picks their own (ADR 0085). */
export function ChangePasswordScreen({ username, onChanged, onLeave }: Props) {
  const [theme, setTheme] = useState<Theme>(() => readTheme());

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    persistTheme(next);
  };

  return (
    <div className="flex min-h-full flex-col bg-background text-foreground">
      <header className="flex items-center justify-between gap-4 px-6 py-5 sm:px-8">
        <span className="text-sm text-muted-foreground">Portal del laboratorio</span>
        <div className="flex items-center gap-1">
          <ThemeToggle theme={theme} onToggle={toggleTheme} />
          <Button type="button" variant="ghost" size="sm" onClick={onLeave}>
            Salir
          </Button>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 pt-6 pb-16">
        <Card className="w-full max-w-100 gap-6 px-2 py-8">
          <CardHeader>
            <CardTitle>
              <h1 className="font-heading text-xl font-semibold tracking-tight">Elegí tu contraseña</h1>
            </CardTitle>
            <CardDescription>
              Entraste con una contraseña temporal. Elegí una nueva que solo sepas vos.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <PasswordForm
              username={username}
              currentLabel="Contraseña temporal"
              submitLabel="Guardar y entrar"
              onChanged={onChanged}
            />
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
