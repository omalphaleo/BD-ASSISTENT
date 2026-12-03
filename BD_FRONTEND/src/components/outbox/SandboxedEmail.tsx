/**
 * The email HTML in a sandboxed iframe (task M5-A8).
 *
 * Needed because the stored email body is never injected into the page: an empty `sandbox`
 * attribute switches every permission off (no scripts, no same-origin access, no popups, no
 * forms), so the preview can only be looked at. It also means the Unsubscribe button inside the
 * preview does not open a mail client; it is a visual check only.
 */

/** Renders the HTML as the recipient would see it, isolated from the application. */
export default function SandboxedEmail({ html }: Readonly<{ html: string }>) {
  return (
    <iframe
      title="Email as the recipient sees it"
      sandbox=""
      srcDoc={html}
      style={{
        width: "100%",
        minHeight: 420,
        border: "1px solid var(--border-subtle)",
        background: "#fff",
      }}
    />
  );
}
