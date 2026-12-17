/**
 * The campaign screens' door to the generated API client (task M4-B2).
 *
 * Needed because the campaign calls must go through the runtime setup of `lib/api-client.ts`
 * (base URL, session cookie, CSRF header, redirect on 401), yet that file may not be edited by
 * this task. Importing it here for its side effect applies that setup before any call, and this
 * module re-exports only the generated functions and types the campaign screens use, so a backend
 * schema change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  addCampaignLeadsCampaignsCampaignIdLeadsPost,
  approveAllLeadsCampaignsCampaignIdApproveAllPost,
  searchLeadsSearchLeadsPost,
  assignCampaignMailboxCampaignsCampaignIdMailboxPut,
  approveSettingsOverrideCampaignsCampaignIdSettingsOverrideApprovePost,
  createCampaignCampaignsPost,
  deleteSettingsOverrideCampaignsCampaignIdSettingsOverrideDelete,
  getSendingDefaultsCampaignsSendingDefaultsGet,
  getSettingsOverrideCampaignsCampaignIdSettingsOverrideGet,
  putSettingsOverrideCampaignsCampaignIdSettingsOverridePut,
  rejectSettingsOverrideCampaignsCampaignIdSettingsOverrideRejectPost,
  downloadCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDownloadGet,
  getCampaignCampaignsCampaignIdGet,
  listCampaignAttachmentsCampaignsCampaignIdAttachmentsGet,
  listCampaignLeadsCampaignsCampaignIdLeadsGet,
  listCampaignsCampaignsGet,
  listOwnMailboxesSendingOwnMailboxesGet,
  listSegmentsSegmentsGet,
  removeCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDelete,
  requestApprovalCampaignsSequencesSequenceIdRequestApprovalPost,
  requestCampaignApprovalCampaignsCampaignIdRequestApprovalPost,
  retryCampaignCampaignsCampaignIdRetryPost,
  submitCampaignCampaignsCampaignIdSubmitPost,
  uploadCampaignAttachmentCampaignsCampaignIdAttachmentsPost,
} from "@/lib/api/sdk.gen";
export type {
  CampaignLeadsAddResponse,
  SearchRow,
  SkippedLead,
  AttachmentListResponse,
  AttachmentResponse,
  CampaignCreate,
  CampaignLeadListResponse,
  CampaignLeadResponse,
  CampaignListResponse,
  CampaignResponse,
  CampaignStatus,
  EligibilityReason,
  EligibilityResult,
  ExclusionCount,
  OwnMailboxResponse,
  SegmentResponse,
  SendingDefaultsResponse,
  SequenceStatus,
  SettingOverrideResponse,
} from "@/lib/api/types.gen";
