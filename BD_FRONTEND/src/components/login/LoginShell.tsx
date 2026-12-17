/**
 * Page frame of the login screen: background, brand and pitch on the left, the form on the right.
 *
 * Needed so the redesign (T-538) is purely presentational: it holds no state and calls no API,
 * and the form it wraps (LoginForm) keeps all sign-in behaviour. Everything is styled by
 * `login.module.css`, so no global token, sidebar or other page changes. The page is light-only
 * on purpose, even if the app offers a dark theme.
 */
import type { ReactNode } from "react";

import {
  BarChartIcon,
  BoltIcon,
  BrandMark,
  MailIcon,
  PaperPlaneIllustration,
  ShieldCheckIcon,
} from "./LoginIcons";
import styles from "./login.module.css";

const FEATURES = [
  { text: "AI-Powered Email Sequences", icon: <MailIcon size={29} /> },
  { text: "Track Performance in Real-Time", icon: <BarChartIcon size={29} /> },
  { text: "Scale Your Outreach Effort", icon: <BoltIcon size={29} /> },
] as const;

/** Soft blobs and a wave behind the content: CSS shapes only, not interactive. */
function Background() {
  return (
    <div className={styles.background} aria-hidden="true">
      <span className={`${styles.blob} ${styles.blobTopLeft}`} />
      <span className={`${styles.blob} ${styles.blobTopRight}`} />
      <span className={`${styles.blob} ${styles.blobBottomRight}`} />
      <svg className={styles.wave} viewBox="0 0 800 260" preserveAspectRatio="none" focusable="false">
        <defs>
          <linearGradient id="login-wave" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#d9e8fb" stopOpacity="0.85" />
            <stop offset="1" stopColor="#e9f1fc" stopOpacity="0.1" />
          </linearGradient>
        </defs>
        <path d="M0 90C140 30 260 150 420 120S690 40 800 90V260H0Z" fill="url(#login-wave)" />
      </svg>
    </div>
  );
}

/** Renders the login frame around `children` (the sign-in card). */
export default function LoginShell({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <main className={styles.page}>
      <Background />
      <div className={styles.layout}>
        <section className={styles.hero} aria-label="About Alphaleo BD">
          <div className={styles.brand}>
            <BrandMark />
            <span className={styles.brandName}>Alphaleo BD</span>
          </div>
          <h1 className={styles.headline}>
            <span>Smarter Outreach.</span>
            <span className={styles.accent}>Stronger Connections.</span>
          </h1>
          <p className={styles.lead}>
            Automate, personalize and grow
            <br />
            your business with Alphaleo.
          </p>
          <ul className={styles.features}>
            {FEATURES.map((feature) => (
              <li key={feature.text}>
                <span className={styles.featureIcon}>{feature.icon}</span>
                {feature.text}
              </li>
            ))}
          </ul>
          <div className={styles.plane}>
            <PaperPlaneIllustration />
          </div>
        </section>
        <div className={styles.cardColumn}>{children}</div>
      </div>
      <footer className={styles.footer}>
        <ShieldCheckIcon size={20} />
        <span>Secure &amp; Trusted</span>
        <span className={styles.footerDivider} aria-hidden="true" />
        <span>Powered by Alphaleo BD</span>
      </footer>
    </main>
  );
}
