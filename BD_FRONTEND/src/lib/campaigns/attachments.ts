/**
 * Pure helpers of the campaign attachment panel (T-218): the accepted types, the size text and
 * the plain-language failure messages.
 *
 * Needed so the limits and wording sit in one tested place and the component only renders.
 * Holds no business rule: the server validates every file; this only mirrors its limits for the
 * file picker and the hint text.
 */

/** The file extensions the server accepts (the picker filters on them; the server decides). */
export const ATTACHMENT_ACCEPT = ".pdf,.docx,.xlsx,.pptx,.png,.jpg,.jpeg";
export const ATTACHMENT_TYPES_TEXT = "PDF, DOCX, XLSX, PPTX, PNG or JPG";

const BYTES_PER_KB = 1024;
const BYTES_PER_MB = 1024 * 1024;

/** A file size for people: "480 KB", "2.4 MB". */
export function formatBytes(bytes: number): string {
  if (bytes >= BYTES_PER_MB) return `${(bytes / BYTES_PER_MB).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / BYTES_PER_KB))} KB`;
}

/** The limits sentence shown under the upload button, built from the server's numbers. */
export function limitsText(maxFiles: number, maxTotalBytes: number): string {
  return `${ATTACHMENT_TYPES_TEXT}. Up to ${maxFiles} files, ${formatBytes(maxTotalBytes).replace(".0", "")} in total. Sent with the first email only.`;
}

function readDetail(error: unknown): string | null {
  if (typeof error === "object" && error !== null && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
  }
  return null;
}

/** Plain-language text for a refused or failed attachment call. */
export function describeAttachmentFailure(status: number | undefined, error?: unknown): string {
  switch (status) {
    case undefined:
      return "Cannot reach the server. Please try again later.";
    case 401:
      return "Your session has ended. Sign in again.";
    case 403:
      return "Not permitted: only the campaign's rep or an admin can change its files.";
    case 404:
      return readDetail(error) ?? "This campaign or file no longer exists.";
    case 409:
    case 413:
    case 415:
    case 422:
      return readDetail(error) ?? "This file cannot be attached.";
    default:
      return "Something went wrong. Please try again.";
  }
}
