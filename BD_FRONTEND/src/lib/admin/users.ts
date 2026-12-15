/**
 * Presentation helpers of the admin Users screen (A7, Step 4).
 *
 * Needed so the table and forms say the same thing everywhere: plain labels for the server's
 * onboarding status and role, and one place that turns a failed call into text. The server decides
 * every status and rule; nothing here validates or computes access. A refusal's own message (for
 * example "Link an active mailbox to your account before inviting users") is shown as is, because
 * the backend writes those sentences for people and they carry no personal data.
 */
import { describeAdminFailure } from "@/lib/admin/sending";
import type { UserListItemResponse, UserRole } from "@/lib/api/types.gen";

/** The onboarding status the server reports for a user. */
export type OnboardingStatus = UserListItemResponse["status"];

/** Label and badge tone for each onboarding status the server can return. */
export const STATUS_PRESENTATION: Record<
  OnboardingStatus,
  Readonly<{ label: string; tone: "success" | "warning" | "danger" | "neutral" }>
> = {
  active: { label: "Active", tone: "success" },
  pending: { label: "Invite pending", tone: "warning" },
  expired: { label: "Invite expired", tone: "danger" },
  inactive: { label: "Deactivated", tone: "neutral" },
};

/** Plain role names for the table and the pickers. */
export const ROLE_LABELS: Record<UserRole, string> = {
  admin: "Admin",
  manager: "Manager",
  rep: "Rep",
};

/** Roles in the order the create and edit forms offer them. */
export const ROLE_OPTIONS: readonly UserRole[] = ["rep", "manager", "admin"];

/**
 * The text of a failed users call: the server's own sentence for a 409 or 400, otherwise the
 * shared admin wording (no answer, not allowed, not found, generic).
 */
export function describeUserFailure(status: number | undefined, error: unknown): string {
  const detail =
    typeof error === "object" && error !== null ? (error as { detail?: unknown }).detail : undefined;
  if ((status === 409 || status === 400) && typeof detail === "string") return detail;
  return describeAdminFailure(status, error);
}

/** The button label for the re-invite action: a pending or expired invite is resent, else reset. */
export function resendActionLabel(status: OnboardingStatus): "Resend invite" | "Reset password" {
  return status === "pending" || status === "expired" ? "Resend invite" : "Reset password";
}
