import type { Theme } from "../lib/theme";
import { MoonIcon, SunIcon } from "./icons";

type Props = {
  theme: Theme;
  onToggle: () => void;
};

export function ThemeToggle({ theme, onToggle }: Props) {
  const toDark = theme !== "dark";
  const label = toDark ? "Cambiar a tema oscuro" : "Cambiar a tema claro";
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={label}
      title={label}
      className="rounded-md border border-(--line) p-1.5 text-(--text-muted) hover:bg-(--bg-hover) hover:text-(--text)"
    >
      {toDark ? <MoonIcon /> : <SunIcon />}
    </button>
  );
}
