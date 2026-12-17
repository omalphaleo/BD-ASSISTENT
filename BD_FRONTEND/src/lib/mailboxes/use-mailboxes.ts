"use client";

/**
 * Data hook and actions for the own-Mailboxes screen (task M7-B5).
 *
 * Needed so the screen only says "show my mailboxes", "connect" or "disconnect" and gets data,
 * an error text and a reload function. Calls the generated client through `lib/mailboxes/api.ts`
 * (the CSRF header is added there); holds no rule, the server decides every result.
 */
import { useCallback, useEffect, useState } from "react";

import {
  connectMailboxConnectionsConnectPost,
  disconnectMailboxConnectionsMailboxIdDisconnectPost,
  listOwnConnectionsMailboxConnectionsGet,
  makePrimaryMailboxConnectionsMailboxIdMakePrimaryPost,
  type OwnConnectionResponse,
} from "./api";
import { describeConnectFailure, describeMailboxFailure, isSafeAuthorizeUrl } from "./mailboxes";

/** The own mailboxes with loading and error state. */
export type OwnMailboxesView = Readonly<{
  items: OwnConnectionResponse[] | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}>;

/** Loads `GET /mailbox-connections` once, and again on `reload()`. `enabled` false skips the request. */
export function useOwnMailboxes(enabled: boolean): OwnMailboxesView {
  const [items, setItems] = useState<OwnConnectionResponse[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(enabled);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    (async () => {
      let nextItems: OwnConnectionResponse[] | null = null;
      let nextError: string | null = null;
      try {
        const result = await listOwnConnectionsMailboxConnectionsGet();
        if (result.data) nextItems = result.data.items;
        else nextError = describeMailboxFailure(result.response?.status);
      } catch {
        nextError = describeMailboxFailure(undefined);
      }
      if (cancelled) return;
      if (nextItems) setItems(nextItems);
      setError(nextError);
      setLoading(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [enabled, tick]);

  const reload = useCallback(() => setTick((value) => value + 1), []);
  return { items, error, loading, reload };
}

/** Result of one action: success (with the updated row for a disconnect) or an error text. */
export type ActionResult =
  | Readonly<{ ok: true; row?: OwnConnectionResponse }>
  | Readonly<{ ok: false; error: string }>;

/** Starts the Microsoft sign-in. On success the browser is sent to Microsoft and does not come back here. */
export async function startConnect(): Promise<ActionResult> {
  try {
    const result = await connectMailboxConnectionsConnectPost();
    const url: unknown = result.data?.authorize_url;
    if (!isSafeAuthorizeUrl(url)) {
      return { ok: false, error: describeConnectFailure(result.response?.status) };
    }
    window.location.assign(url);
    return { ok: true };
  } catch {
    return { ok: false, error: describeConnectFailure(undefined) };
  }
}

/** Makes one own mailbox the primary one (approval emails leave from it); returns the updated row. */
export async function makePrimaryMailbox(mailboxId: string): Promise<ActionResult> {
  try {
    const result = await makePrimaryMailboxConnectionsMailboxIdMakePrimaryPost({
      path: { mailbox_id: mailboxId },
    });
    if (result.data) return { ok: true, row: result.data };
    return { ok: false, error: describeMailboxFailure(result.response?.status) };
  } catch {
    return { ok: false, error: describeMailboxFailure(undefined) };
  }
}

/** Removes the connection of one own mailbox and returns the updated row. */
export async function disconnectMailbox(mailboxId: string): Promise<ActionResult> {
  try {
    const result = await disconnectMailboxConnectionsMailboxIdDisconnectPost({
      path: { mailbox_id: mailboxId },
    });
    if (result.data) return { ok: true, row: result.data };
    return { ok: false, error: describeMailboxFailure(result.response?.status) };
  } catch {
    return { ok: false, error: describeMailboxFailure(undefined) };
  }
}
