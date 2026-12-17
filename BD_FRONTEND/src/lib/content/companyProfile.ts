/**
 * Pure helpers of the Company details card (T-526, Stage B of the company signature).
 *
 * Needed so the card's field list, its helper texts, the "what changed" check, the request body
 * and the mapping of a 422 message to its field live in one tested place and the component only
 * draws them. Presentation only: the server validates every value and decides who may save.
 */
import type { CompanyProfileResponse, CompanyProfileUpdate } from "@/lib/content/api";

/** The six editable values, in the order the card shows them (two per row). */
export const COMPANY_FIELDS = [
  { key: "website", label: "Website", helper: "Must start with https://", error: "The website" },
  {
    key: "linkedin_url",
    label: "LinkedIn page",
    helper: "Must start with https://",
    error: "The LinkedIn address",
  },
  {
    key: "logo_url",
    label: "Logo image link",
    helper: "An https link to a .png, .jpg, .gif or .webp image",
    error: "The logo address",
  },
  {
    key: "location",
    label: "Location",
    helper: "Plain text, optional. If empty, this line is left out of the signature.",
    error: "The location",
  },
  {
    key: "tagline",
    label: "Tagline",
    helper: "Plain text, optional. If empty, this line is left out of the signature.",
    error: "The tagline",
  },
  {
    key: "default_title",
    label: "Default job title",
    helper: "Plain text, optional. If empty, this line is left out of the signature.",
    error: "The default title",
  },
] as const;

export type CompanyFieldKey = (typeof COMPANY_FIELDS)[number]["key"];

/** The editable values as the form holds them (strings only; the version is kept apart). */
export type CompanyDraft = Record<CompanyFieldKey, string>;

/** Shown when the server answers 409: someone saved first. */
export const COMPANY_CONFLICT_MESSAGE =
  "These details were changed by someone else. Reload and try again.";

/** The form values of a loaded profile. */
export function toCompanyDraft(profile: CompanyProfileResponse): CompanyDraft {
  return Object.fromEntries(COMPANY_FIELDS.map((f) => [f.key, profile[f.key]])) as CompanyDraft;
}

/** True when any value differs from the last saved ones (surrounding spaces do not count). */
export function hasCompanyChanges(saved: CompanyProfileResponse, draft: CompanyDraft): boolean {
  return COMPANY_FIELDS.some((f) => draft[f.key].trim() !== saved[f.key]);
}

/** The PUT body: the server takes the complete set, so every value plus the version the GET gave. */
export function buildCompanyUpdate(
  saved: CompanyProfileResponse,
  draft: CompanyDraft,
): CompanyProfileUpdate {
  const values = Object.fromEntries(COMPANY_FIELDS.map((f) => [f.key, draft[f.key].trim()]));
  return { ...(values as CompanyDraft), version: saved.version };
}

/**
 * The field a 422 message belongs to. The server starts each message with the field's name
 * ("The website must be ..."), so the card can show it under that box; null when none matches.
 */
export function fieldOfCompanyError(message: string): CompanyFieldKey | null {
  return COMPANY_FIELDS.find((f) => message.startsWith(f.error))?.key ?? null;
}

/** True for a non-empty https link; the logo preview is drawn only for one. */
export function isHttpsImageLink(value: string): boolean {
  return /^https:\/\/\S+$/i.test(value.trim());
}
