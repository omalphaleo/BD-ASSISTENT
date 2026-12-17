/**
 * Unit tests for the Company details helpers (T-526).
 *
 * Needed so the change check, the request body and the mapping of a 422 message to its field
 * cannot regress unnoticed. Pure functions: no component is rendered and no request is sent.
 */
import { describe, expect, it } from "vitest";

import {
  buildCompanyUpdate,
  fieldOfCompanyError,
  hasCompanyChanges,
  isHttpsImageLink,
  toCompanyDraft,
} from "@/lib/content/companyProfile";

const saved = {
  website: "https://alphaleo.tech/",
  linkedin_url: "https://www.linkedin.com/company/alphaleo/home/",
  logo_url: "",
  location: "Hyderabad, Telangana",
  tagline: "",
  default_title: "",
  version: 5,
};

describe("company profile helpers", () => {
  it("sees no change in an untouched or only space-padded draft", () => {
    const draft = toCompanyDraft(saved);
    expect(hasCompanyChanges(saved, draft)).toBe(false);
    expect(hasCompanyChanges(saved, { ...draft, location: " Hyderabad, Telangana " })).toBe(false);
    expect(hasCompanyChanges(saved, { ...draft, tagline: "Hi" })).toBe(true);
  });

  it("builds the complete body with trimmed values and the version of the GET", () => {
    const draft = { ...toCompanyDraft(saved), tagline: "  Simple CRM " };
    expect(buildCompanyUpdate(saved, draft)).toEqual({ ...saved, tagline: "Simple CRM" });
  });

  it("maps a 422 message to the field it names", () => {
    expect(fieldOfCompanyError("The website must be a web address that starts with https://.")).toBe(
      "website",
    );
    expect(fieldOfCompanyError("The logo address must be an https:// image address.")).toBe(
      "logo_url",
    );
    expect(fieldOfCompanyError("The default title is too long.")).toBe("default_title");
    expect(fieldOfCompanyError("Something else")).toBeNull();
  });

  it("previews only a non-empty https link", () => {
    expect(isHttpsImageLink("https://a.test/x.png")).toBe(true);
    expect(isHttpsImageLink("http://a.test/x.png")).toBe(false);
    expect(isHttpsImageLink("")).toBe(false);
  });
});
