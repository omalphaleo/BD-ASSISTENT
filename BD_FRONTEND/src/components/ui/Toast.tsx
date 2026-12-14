"use client";

/**
 * The shared Toast: short confirmations and errors that appear without moving the page.
 *
 * Needed so "Saved" or "Could not save" is announced to screen readers (an aria-live region) and
 * seen by everyone, instead of being a line that pushes content down. Success and info messages
 * close themselves after a few seconds; errors stay until dismissed so they cannot be missed.
 * `useToast()` outside a provider does nothing, so components stay usable in isolation (tests).
 */
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";

import Button from "@/components/ui/Button";
import styles from "@/components/ui/ui.module.css";

export type ToastKind = "success" | "info" | "error";
type ToastItem = Readonly<{ id: number; kind: ToastKind; message: string }>;
type Notify = (message: string, kind?: ToastKind) => void;

const AUTO_DISMISS_MS = 6000;
const ToastContext = createContext<Notify>(() => undefined);

/** Returns the function that shows a toast: `notify("Campaign saved")`. */
export function useToast(): Notify {
  return useContext(ToastContext);
}

/** Mounts the toast region once, near the root of the signed-in app. */
export function ToastProvider({ children }: Readonly<{ children: ReactNode }>) {
  const [items, setItems] = useState<readonly ToastItem[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
  }, []);

  const notify = useCallback<Notify>(
    (message, kind = "success") => {
      const id = nextId.current++;
      setItems((current) => [...current, { id, kind, message }]);
      if (kind !== "error") window.setTimeout(() => dismiss(id), AUTO_DISMISS_MS);
    },
    [dismiss],
  );

  const value = useMemo(() => notify, [notify]);
  return (
    <ToastContext.Provider value={value}>
      {children}
      {/* Polite for success and info; errors use role="alert" so they interrupt. */}
      <div className={styles.toastRegion} aria-live="polite">
        {items.map((item) => (
          <div
            key={item.id}
            role={item.kind === "error" ? "alert" : "status"}
            className={`${styles.toast} ${styles[`toast_${item.kind}`]}`}
          >
            <span>{item.message}</span>
            <Button variant="tertiary" size="sm" onClick={() => dismiss(item.id)}>
              Dismiss
            </Button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
