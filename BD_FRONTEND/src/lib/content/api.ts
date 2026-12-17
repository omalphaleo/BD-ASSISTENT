/**
 * Single entry point for the content screens' API calls and types (task M4-A5).
 *
 * Needed because `lib/api-client.ts` (owned by Developer B) re-exports only a fixed list of the
 * generated calls and has none of the knowledge-base or content-setting ones, and the M4 rules
 * say not to edit it. The side-effect import below runs its setup (base URL, session cookie,
 * CSRF header, 401 redirect), so every call re-exported here goes through the same client the
 * rest of the app uses. Holds no business rules; the server decides everything.
 */
import "@/lib/api-client";

export {
  aiAssistSectionContentAiAssistSectionPost,
  approveKnowledgeItemKnowledgeItemsItemIdApprovePost,
  createKnowledgeItemKnowledgeItemsPost,
  getCompanyProfileContentCompanyProfileGet,
  getIndustryProfileVersionsContentProfilesIndustryKeyVersionsGet,
  getSizeProfileVersionsContentProfilesSizeKeyVersionsGet,
  getStructureVersionsContentStructuresStepVersionsGet,
  getVoiceContentVoiceGet,
  getVoiceVersionsContentVoiceVersionsGet,
  listIndustryProfilesContentProfilesIndustryGet,
  listKnowledgeItemsKnowledgeItemsGet,
  listSizeProfilesContentProfilesSizeGet,
  listStructuresContentStructuresGet,
  restoreIndustryProfileDefaultContentProfilesIndustryKeyRestoreDefaultPost,
  restoreSizeProfileDefaultContentProfilesSizeKeyRestoreDefaultPost,
  restoreStructureDefaultContentStructuresStepRestoreDefaultPost,
  restoreIndustryProfileVersionContentProfilesIndustryKeyVersionsVersionNumberRestorePost,
  restoreSizeProfileVersionContentProfilesSizeKeyVersionsVersionNumberRestorePost,
  restoreStructureVersionContentStructuresStepVersionsVersionNumberRestorePost,
  restoreVoiceDefaultContentVoiceRestoreDefaultPost,
  restoreVoiceVersionContentVoiceVersionsVersionNumberRestorePost,
  retireKnowledgeItemKnowledgeItemsItemIdRetirePost,
  updateCompanyProfileContentCompanyProfilePut,
  updateIndustryProfileContentProfilesIndustryKeyPatch,
  updateKnowledgeItemKnowledgeItemsItemIdPatch,
  updateSizeProfileContentProfilesSizeKeyPatch,
  updateStructureContentStructuresStepPatch,
  updateVoiceContentVoicePatch,
} from "@/lib/api/sdk.gen";
export type {
  AssistSection,
  CompanyProfileResponse,
  CompanyProfileUpdate,
  ConfigVersionListResponse,
  ConfigVersionResponse,
  EmailStructureStep,
  EmbeddingStatus,
  IndustryProfileKey,
  IndustryProfileResponse,
  KnowledgeItemCreate,
  KnowledgeItemResponse,
  KnowledgeItemStatus,
  KnowledgeItemType,
  KnowledgeItemUpdate,
  ProfileGuidanceUpdate,
  SectionResponse,
  SectionUpdate,
  SizeProfileKey,
  SizeProfileResponse,
  StructureResponse,
  StructureUpdate,
  VoiceResponse,
  VoiceUpdate,
} from "@/lib/api/types.gen";
