"use client";

/**
 * The "Company details" card of the Email structures page (T-526).
 *
 * Needed so an admin can edit the company details that fill the email signature (website,
 * LinkedIn page, logo, location, tagline, default job title) next to the structures that use
 * them, and so every other role can see the same values read-only. It loads the details, sends
 * the complete set with the version the GET returned (a stale version answers 409 and offers
 * a reload), shows the server's 422 message under the matching field and a small logo preview.
 * The role only decides the layout; the server enforces who may save and every value rule.
 */
import { useId, useState, type FormEvent } from "react";

import Notice, { type NoticeMessage } from "@/components/content/Notice";
import TextField from "@/components/ui/TextField";
import {
  getCompanyProfileContentCompanyProfileGet,
  updateCompanyProfileContentCompanyProfilePut,
  type CompanyProfileResponse,
} from "@/lib/content/api";
import {
  COMPANY_CONFLICT_MESSAGE,
  COMPANY_FIELDS,
  buildCompanyUpdate,
  fieldOfCompanyError,
  hasCompanyChanges,
  isHttpsImageLink,
  toCompanyDraft,
  type CompanyDraft,
  type CompanyFieldKey,
} from "@/lib/content/companyProfile";
import { describeContentFailure } from "@/lib/content/messages";
import { useLoad } from "@/lib/content/useLoad";

/** The logo at about 96px; a plain text note replaces it when the image cannot load. */
function LogoPreview({ url }: Readonly<{ url: string }>) {
  // The address that failed, so a changed address gets a fresh try without an effect.
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  if (failedUrl === url) {
    return <p className="field-hint company-logo-fallback">The logo could not be shown.</p>;
  }
  return (
    // A plain img on purpose: the address is any https image, so next/image cannot optimise it.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className="company-logo-preview"
      src={url}
      alt="Alphaleo logo"
      width={96}
      onError={() => setFailedUrl(url)}
    />
  );
}

/** The form for one loaded set of details; remounted with fresh data after a reload. */
function CompanyForm({
  profile,
  isAdmin,
  onReload,
}: Readonly<{ profile: CompanyProfileResponse; isAdmin: boolean; onReload: () => void }>) {
  // The last saved details: the starting point for "what changed", replaced after each save.
  const [saved, setSaved] = useState(profile);
  const [draft, setDraft] = useState<CompanyDraft>(toCompanyDraft(profile));
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<NoticeMessage | null>(null);
  const [fieldError, setFieldError] = useState<{ key: CompanyFieldKey; text: string } | null>(null);
  const [conflict, setConflict] = useState(false);
  const hasChanges = hasCompanyChanges(saved, draft);

  async function handleSave(event?: FormEvent) {
    event?.preventDefault();
    if (!isAdmin || busy || !hasChanges) return;
    setBusy(true);
    setNotice(null);
    setFieldError(null);
    setConflict(false);
    const result = await updateCompanyProfileContentCompanyProfilePut({
      body: buildCompanyUpdate(saved, draft),
    });
    setBusy(false);
    if (result.data) {
      setSaved(result.data);
      setDraft(toCompanyDraft(result.data));
      setNotice({ kind: "success", text: "Company details saved." });
      return;
    }
    const status = result.response?.status;
    if (status === 409) {
      setConflict(true);
      return;
    }
    const text = describeContentFailure(status, result.error);
    // A 422 names its field: show it under that box; any other failure is a card-level alert.
    const key = status === 422 ? fieldOfCompanyError(text.replace(/^Not saved: /, "")) : null;
    if (key) setFieldError({ key, text: text.replace(/^Not saved: /, "") });
    else setNotice({ kind: "error", text });
  }

  return (
    <form onSubmit={(event) => void handleSave(event)} aria-label="Company details">
      <div className="company-fields">
        {COMPANY_FIELDS.map((field) => {
          const box = (
            <TextField
              key={field.key}
              wrapperClassName="company-field"
              label={field.label}
              helperText={field.helper}
              error={fieldError?.key === field.key ? fieldError.text : null}
              disabled={!isAdmin}
              value={draft[field.key]}
              onChange={(event) => setDraft({ ...draft, [field.key]: event.target.value })}
            />
          );
          if (field.key !== "logo_url") return box;
          // The preview sits beside the logo box once it holds an https address.
          return (
            <div key={field.key} className="company-logo-row">
              {box}
              {isHttpsImageLink(draft.logo_url) && <LogoPreview url={draft.logo_url.trim()} />}
            </div>
          );
        })}
      </div>

      {conflict && (
        <p className="notice notice-error" role="alert">
          <span>{COMPANY_CONFLICT_MESSAGE}</span>
          <button className="button button-secondary" type="button" onClick={onReload}>
            Reload
          </button>
        </p>
      )}
      <Notice message={isAdmin ? notice : null} onClose={() => setNotice(null)} />

      {isAdmin ? (
        <div className="card-footer">
          <div className="editable-field-actions">
            <button
              type="submit"
              className="button button-small"
              aria-label="Save company details"
              disabled={busy || !hasChanges}
            >
              {busy ? "Saving…" : "Save"}
            </button>
          </div>
        </div>
      ) : (
        <p className="field-hint">Only an admin can change these details.</p>
      )}
    </form>
  );
}

/** Loads the company details and draws the card with its loading and error states. */
export default function CompanyDetailsCard({ isAdmin }: Readonly<{ isAdmin: boolean }>) {
  const { data, error, loading, reload } = useLoad(() =>
    getCompanyProfileContentCompanyProfileGet(),
  );
  const headingId = useId();
  return (
    <section className="card company-card" aria-labelledby={headingId}>
      <h2 id={headingId}>Company details</h2>
      <p className="muted">Used in the email signature. Changes apply to emails sent from now on.</p>
      {/* While (re)loading the form is not drawn, so a reload always starts from the new data. */}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && error && (
        <p className="notice notice-error" role="alert">
          <span>{error}</span>
          <button className="button button-secondary" type="button" onClick={reload}>
            Try again
          </button>
        </p>
      )}
      {!loading && data && <CompanyForm profile={data} isAdmin={isAdmin} onReload={reload} />}
    </section>
  );
}
