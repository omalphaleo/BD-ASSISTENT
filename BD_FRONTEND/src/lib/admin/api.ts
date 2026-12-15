/**
 * The admin sending screens' door to the generated API client (task M5-A9).
 *
 * Needed because every call must go through the runtime setup of `lib/api-client.ts` (base URL,
 * session cookie, CSRF header, redirect on 401). Importing it here applies that setup, and this
 * module re-exports only the generated functions and types these screens use, so a backend schema
 * change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  advanceClockTestClockAdvancePost,
  createMailboxSendingMailboxesPost,
  createUserUsersPost,
  deactivateUserUsersUserIdDeactivatePost,
  getClockTestClockGet,
  getDefaultTimezoneSendingDefaultTimezoneGet,
  getLimitsSendingLimitsGet,
  getTestRecipientsSendingTestRecipientsGet,
  listMailboxesSendingMailboxesGet,
  listUsersUsersGet,
  putDefaultTimezoneSendingDefaultTimezonePut,
  putLimitsSendingLimitsPut,
  putTestRecipientsSendingTestRecipientsPut,
  reactivateUserUsersUserIdReactivatePost,
  resendInviteUsersUserIdResendInvitePost,
  resetClockTestClockResetPost,
  updateMailboxSendingMailboxesMailboxIdPatch,
  updateUserUsersUserIdPatch,
} from "@/lib/api/sdk.gen";
export type {
  ClockAdvanceRequest,
  ClockStateResponse,
  DefaultTimezoneResponse,
  LimitsResponse,
  LimitValues,
  MailboxResponse,
  TestRecipientsResponse,
  UserDetailResponse,
  UserListItemResponse,
  UserRole,
} from "@/lib/api/types.gen";
