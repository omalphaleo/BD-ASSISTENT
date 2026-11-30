/**
 * Root layout of the Alphaleo BD frontend.
 *
 * Next.js requires one root layout that wraps every page; it sets the document
 * language and title and loads the global stylesheet (B3). The signed-in shell and the session
 * check live in `(app)/layout.tsx`, so the login page stays outside them.
 */
import type { Metadata } from "next";
import type { ReactNode } from "react";

import { THEME_INIT_SCRIPT } from "@/lib/theme";

import "./globals.css";

export const metadata: Metadata = {
  title: "Alphaleo BD",
  description: "Internal outbound business development tool",
};

/**
 * Wraps every route in the base HTML document. The inline script sets `data-theme` before first
 * paint (stored choice, else the OS setting) so there is no flash of the wrong theme;
 * `suppressHydrationWarning` is needed because the attribute differs from the server HTML.
 */
export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
