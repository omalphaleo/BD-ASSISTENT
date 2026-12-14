/**
 * The Outbox and campaign-operation screens' door to the generated API client (task M5-A8).
 *
 * Needed because every call must go through the runtime setup of `lib/api-client.ts` (base URL,
 * session cookie, CSRF header, redirect on 401). Importing it here applies that setup, and this
 * module re-exports only the generated functions and types these screens use, so a backend schema
 * change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  downloadResultsCampaignsCampaignIdResultsCsvGet,
  getAvailableSlotsCampaignsAvailableSlotsGet,
  getEstimateCampaignsCampaignIdEstimateGet,
  getOutboxMessageOutboxMessageIdGet,
  getSendingModeComplianceSendingModeGet,
  getSendingStatusCampaignsCampaignIdSendingStatusGet,
  listCampaignsCampaignsGet,
  listOutboxOutboxGet,
  listOwnMailboxesSendingOwnMailboxesGet,
  pauseCampaignCampaignsCampaignIdPausePost,
  resumeCampaignCampaignsCampaignIdResumePost,
  startCampaignCampaignsCampaignIdStartPost,
} from "@/lib/api/sdk.gen";
export type {
  AvailableSlotsResponse,
  StartSlot,
  CampaignEstimateResponse as EstimateResponse,
  CampaignListResponse,
  EmailStructureStep,
  LeadSendingRow,
  OutboxDetail,
  OutboxItem,
  OutboxListResponse,
  OutreachMessageStatus,
  PauseResponse,
  ResumeResponse,
  SendingStatusResponse,
  StartResponse,
  StepCell,
} from "@/lib/api/types.gen";
