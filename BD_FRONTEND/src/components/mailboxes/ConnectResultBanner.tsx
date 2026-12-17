/**
 * The success or error banner shown after Microsoft sends the browser back (task M7-B5).
 *
 * Needed so a Rep sees what happened ("connected", or why not) instead of a silent page. The
 * message is chosen by `lib/mailboxes/mailboxes.ts` from a fixed reason code; the raw code and
 * any other query text are never rendered.
 */
export type ConnectResult = Readonly<{ kind: "success" | "error"; text: string }>;

/** Renders one banner; errors use `role="alert"`, success uses `role="status"`. */
export default function ConnectResultBanner({ result }: Readonly<{ result: ConnectResult }>) {
  const isError = result.kind === "error";
  return (
    <p className={isError ? "notice notice-error" : "notice notice-success"} role={isError ? "alert" : "status"}>
      {result.text}
    </p>
  );
}
