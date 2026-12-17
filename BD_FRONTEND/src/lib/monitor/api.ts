/**
 * The execution monitor's door to the generated API client.
 *
 * Needed because every call must go through the runtime setup of `lib/api-client.ts` (base URL,
 * session cookie, CSRF header, redirect on 401). Importing it here applies that setup, and this
 * module re-exports only the generated functions and types the monitor uses, so a backend schema
 * change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  adminFinalizeChangesCampaignsCampaignIdPauseReviewAdminFinalizePost,
  approveChangeCampaignsCampaignIdPauseReviewChangesChangeIdApprovePost,
  approveChangesCampaignsCampaignIdApproveChangesPost,
  rejectChangeCampaignsCampaignIdPauseReviewChangesChangeIdRejectPost,
  assistMessageCampaignsCampaignIdMessagesMessageIdAiAssistPost,
  editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch,
  setMessageCheckIgnoredCampaignsCampaignIdMessagesMessageIdChecksCheckIgnorePut,
  inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet,
  editMessageCampaignsCampaignIdMessagesMessageIdPatch,
  getActivityCampaignsCampaignIdActivityGet,
  getMessageCampaignsCampaignIdMessagesMessageIdGet,
  getMonitorCampaignsCampaignIdMonitorGet,
  getPauseReviewCampaignsCampaignIdPauseReviewGet,
  getQueueCampaignsCampaignIdQueueGet,
  pauseCampaignCampaignsCampaignIdPausePost,
  rejectChangesCampaignsCampaignIdRejectChangesPost,
  removeLeadCampaignsCampaignIdMessagesMessageIdRemoveLeadPost,
  resumeCampaignCampaignsCampaignIdResumePost,
  submitChangesCampaignsCampaignIdPauseReviewSubmitPost,
} from "@/lib/api/sdk.gen";
export type {
  InspectResponse,
  InspectStep,
  MessageDetail,
  MonitorResponse,
  PauseChangeItem,
  PauseReviewResponse,
  QueueFilter,
  QueueResponse,
  QueueRow,
  TimelineEntry as CampaignTimelineEntry,
  TimelineGroup as CampaignTimelineGroup,
  AppMailTimelineSchemasTimelineResponse as CampaignTimelineResponse,
  ValidatorCheck,
} from "@/lib/api/types.gen";
