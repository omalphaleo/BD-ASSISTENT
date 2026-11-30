"use client";

/**
 * Sun/Moon button that switches between light and dark theme (task T-173).
 *
 * Needed so users can override the OS setting. It reads the theme the init script already put on
 * <html>, flips it, saves the choice in localStorage and updates `data-theme`. Holds no rules
 * beyond that; colours come from the CSS tokens in globals.css.
 */
import { useEffect, useState } from "react";

import { applyTheme, readStoredTheme, storeTheme, systemTheme, type Theme } from "@/lib/theme";

/** Renders an accessible toggle whose label names the theme it will switch to. */
export default function ThemeToggle() {
  // null until mounted: the server cannot know the theme, so render a neutral button first.
  const [theme, setTheme] = useState<Theme | null>(null);

  useEffect(() => {
    // Reading browser state after mount is the point of this effect.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setTheme(readStoredTheme() ?? systemTheme());
  }, []);

  function toggle() {
    const next: Theme = theme === "dark" ? "light" : "dark";
    applyTheme(next);
    storeTheme(next);
    setTheme(next);
  }

  const label = theme === "dark" ? "Switch to light theme" : "Switch to dark theme";

  return (
    <button type="button" className="icon-button" onClick={toggle} aria-label={label} title={label}>
      {theme === "dark" ? (
        // Sun: shown in dark mode, click for light.
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
        </svg>
      ) : (
        // Moon: shown in light mode, click for dark.
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
        </svg>
      )}
    </button>
  );
}
