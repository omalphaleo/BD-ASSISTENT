"use client";

/**
 * Email and password login form (task B3).
 *
 * Needed as the entry to the app: it calls the generated `loginAuthLoginPost`, which sets the
 * session cookie, and remembers the CSRF token the answer carries (task B12). The login call
 * itself is sent without a token. The form decides nothing; it shows the server's answer. Any 401 gets one
 * fixed message, so the screen never reveals whether the email or the password was wrong.
 * The look (T-538: card, icons, show/hide eye) is presentation only, scoped by login.module.css;
 * the brand and pitch live in login/LoginShell.tsx.
 */
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { loginAuthLoginPost } from "@/lib/api-client";
import {
  ArrowRightIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  MailIcon,
} from "@/components/login/LoginIcons";
import styles from "@/components/login/login.module.css";
import { setCsrfToken } from "@/lib/csrf";

const AFTER_LOGIN_PATH = "/leads";
const MESSAGE_BAD_CREDENTIALS = "Incorrect email or password.";
// The backend's generic 401 sentence; any other 401 text is the "temporary password expired" one.
const SERVER_GENERIC_401_DETAIL = "Invalid email or password";
const MESSAGE_REJECTED =
  "The request was rejected. Open the app at its configured address and try again.";
const MESSAGE_UNREACHABLE = "Cannot reach the server. Please try again later.";

/** Renders the login form and moves to the app shell after a successful login. */
export default function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // Presentation only: whether the password field currently shows its text.
  const [showPassword, setShowPassword] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);

    const result = await loginAuthLoginPost({ body: { email, password } });
    setSubmitting(false);

    if (result.data) {
      // Ready for the first state-changing call even before the server layout renews it.
      setCsrfToken(result.data.csrf_token);
      // replace: Back must not return to the login form. refresh: re-run the server layout
      // so it sees the new session cookie.
      router.replace(AFTER_LOGIN_PATH);
      router.refresh();
      return;
    }

    const status = result.response?.status;
    if (status === 401) {
      // One fixed message for every wrong-credentials case. The only other 401 the server sends
      // is "temporary password expired", and it does so only after the password was correct (A7,
      // D7), so showing its own sentence reveals nothing.
      const detail = result.error?.detail;
      const isExpired = typeof detail === "string" && detail !== SERVER_GENERIC_401_DETAIL;
      setError(isExpired ? detail : MESSAGE_BAD_CREDENTIALS);
    } else if (status === 403) {
      // The backend refuses a login from a page whose origin is not the configured frontend
      // origin (A8). The body is the same for every cause, so the message stays general.
      setError(MESSAGE_REJECTED);
    } else if (status === 422) {
      // The backend's 422 body carries only type, loc and msg (never the submitted values).
      // `detail` is a list for 422 but a plain string for the 403 body, so check which it is.
      const detail = result.error?.detail;
      const details = Array.isArray(detail) ? detail : [];
      setError(details.map((item) => item.msg).join(" ") || MESSAGE_BAD_CREDENTIALS);
    } else {
      setError(MESSAGE_UNREACHABLE); // no response: network or CORS failure, or a 5xx
    }
  }

  return (
    <form className={styles.card} onSubmit={handleSubmit}>
      <h2 className={styles.title}>
        Welcome Back <span aria-hidden="true">👋</span>
      </h2>
      <p className={styles.subtitle}>Sign in to your Alphaleo BD account</p>
      <label className={styles.label} htmlFor="login-email">
        Email
      </label>
      <div className={styles.inputBox}>
        <MailIcon size={28} />
        <input
          id="login-email"
          className={styles.input}
          type="email"
          name="email"
          autoComplete="username"
          placeholder="Enter your email address"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </div>
      <label className={styles.label} htmlFor="login-password">
        Password
      </label>
      <div className={styles.inputBox}>
        <LockIcon size={28} />
        <input
          id="login-password"
          className={styles.input}
          type={showPassword ? "text" : "password"}
          name="password"
          autoComplete="current-password"
          placeholder="Enter your password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <button
          type="button"
          className={styles.eyeButton}
          aria-label={showPassword ? "Hide password" : "Show password"}
          aria-pressed={showPassword}
          onClick={() => setShowPassword((shown) => !shown)}
        >
          {showPassword ? <EyeOffIcon size={28} /> : <EyeIcon size={28} />}
        </button>
      </div>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <button className={styles.submit} type="submit" disabled={submitting}>
        {submitting ? (
          "Signing in…"
        ) : (
          <>
            Sign In <ArrowRightIcon size={29} />
          </>
        )}
      </button>
    </form>
  );
}
