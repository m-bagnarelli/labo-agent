const THEME_KEY = "labo-admin-theme";
const LIGHT_THEME_COLOR = "#f5f3ed";
const DARK_THEME_COLOR = "#0d0c0a";

export type Theme = "dark" | "light";

export function readTheme(): Theme {
  const stored = localStorage.getItem(THEME_KEY);
  if (stored === "light" || stored === "dark") return stored;
  return "light";
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
  const color = theme === "dark" ? DARK_THEME_COLOR : LIGHT_THEME_COLOR;
  const themeColor = document.querySelector('meta[name="theme-color"]');
  if (themeColor) themeColor.setAttribute("content", color);
  const colorScheme = document.querySelector('meta[name="color-scheme"]');
  if (colorScheme) colorScheme.setAttribute("content", theme);
}

export function persistTheme(theme: Theme): void {
  localStorage.setItem(THEME_KEY, theme);
  applyTheme(theme);
}
