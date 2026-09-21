import { MoonIcon, SunIcon } from "lucide-react";

import type { Theme } from "../lib/theme";
import { Button } from "@/components/ui/button";

type Props = {
  theme: Theme;
  onToggle: () => void;
};

export function ThemeToggle({ theme, onToggle }: Props) {
  const toDark = theme !== "dark";
  const label = toDark ? "Cambiar a tema oscuro" : "Cambiar a tema claro";
  return (
    <Button
      type="button"
      variant="outline"
      size="icon-sm"
      onClick={onToggle}
      aria-label={label}
      title={label}
    >
      {toDark ? <MoonIcon data-icon="inline-start" /> : <SunIcon data-icon="inline-start" />}
    </Button>
  );
}
