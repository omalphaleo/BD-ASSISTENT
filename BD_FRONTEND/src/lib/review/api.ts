/**
 * The review screens' door to the generated API client (task M4-B5).
 *
 * Needed because the review calls must go through the runtime setup of `lib/api-client.ts`
 * (base URL, session cookie, CSRF header, redirect on 401). Importing it here for its side effect
 * applies that setup before any call, and this module re-exports only the generated functions and
 * types the review screens use, so a backend schema change that breaks one fails
 * `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  approveSequenceSequencesSequenceIdApprovePost,
  assistEmailSequencesSequenceIdEmailsStepAiAssistPost,
  editEmailSequencesSequenceIdEmailsStepPatch,
  getSequenceSequencesSequenceIdGet,
  listSequencesSequencesGet,
  previewEmailSequencesSequenceIdEmailsStepPreviewGet,
  regenerateSequenceSequencesSequenceIdRegeneratePost,
  rejectSequenceSequencesSequenceIdRejectPost,
  sendBackSequenceSequencesSequenceIdSendBackPost,
  setCheckIgnoredSequencesSequenceIdEmailsStepChecksCheckIgnorePut,
  undoRejectionSequencesSequenceIdUndoRejectionPost,
} from "@/lib/api/sdk.gen";
export type {
  CheckResultResponse,
  CheckStatus,
  DraftPreviewResponse,
  DraftValidationStatus,
  EmailAiAssistRequest,
  EmailAiAssistResponse,
  EmailChatTurn,
  EmailDetail,
  GuidanceResponse,
  SequenceDetail,
  SequenceListResponse,
  SequenceStatus,
  SequenceSummary,
  UsedKnowledgeItem,
  ValidatorCheck,
} from "@/lib/api/types.gen";
