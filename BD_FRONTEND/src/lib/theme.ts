/**
 * Light/dark theme helpers shared by the root layout and the theme toggle (task T-173).
 *
 * Needed so the stored choice, the OS setting and the `data-theme` attribute on <html> follow one
 * set of rules: a saved choice wins, otherwise `prefers-color-scheme`. Storage can throw (private
 * windows, blocked site data), so every access is wrapped and the theme still works without it.
 */
export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "alphaleo-theme";

/**
 * Inline script run in <head> before first paint. Kept as a string because it must execute
 * before React hydrates; it duplicates `resolveInitialTheme` on purpose (no imports possible).
 */
export const THEME_INIT_SCRIPT = `(function(){try{var t=null;try{t=localStorage.getItem("${THEME_STORAGE_KEY}")}catch(e){}if(t!=="light"&&t!=="dark"){t=window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"}document.documentElement.setAttribute("data-theme",t)}catch(e){document.documentElement.setAttribute("data-theme","light")}})();`;

/** Reads the saved choice, or null when nothing valid is stored (or storage is unavailable). */
export function readStoredTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null;
  }
}

/** Saves the choice; silently skipped when storage is unavailable (the theme still applies). */
export function storeTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage blocked: the choice lasts until the page is closed, which is acceptable.
  }
}

/** The theme to use when nothing is saved: the OS setting, light when it cannot be read. */
export function systemTheme(): Theme {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** Sets `data-theme` on the root element. */
export function applyTheme(theme: Theme): void {
  document.documentElement.setAttribute("data-theme", theme);
}
