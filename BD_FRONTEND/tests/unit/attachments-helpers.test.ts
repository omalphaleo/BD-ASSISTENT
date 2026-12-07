/**
 * Tests of the attachment helpers (T-218): size text, limits sentence and failure messages.
 *
 * Needed because the limits and wording are shown to every rep and admin; the server enforces
 * the rules, these only guard that the screen text matches them.
 */
import { describe, expect, it } from "vitest";

import {
  ATTACHMENT_ACCEPT,
  describeAttachmentFailure,
  formatBytes,
  limitsText,
} from "@/lib/campaigns/attachments";

describe("attachment helpers", () => {
  it("formats sizes in KB and MB", () => {
    expect(formatBytes(10)).toBe("1 KB");
    expect(formatBytes(480 * 1024)).toBe("480 KB");
    expect(formatBytes(2.4 * 1024 * 1024)).toBe("2.4 MB");
  });

  it("shows the types, the file count and the 10 MB limit, and says first email only", () => {
    const text = limitsText(5, 10 * 1024 * 1024);
    expect(text).toContain("PDF, DOCX, XLSX, PPTX, PNG or JPG");
    expect(text).toContain("Up to 5 files, 10 MB in total");
    expect(text).toContain("first email only");
  });

  it("offers only the six allowed types to the file picker", () => {
    expect(ATTACHMENT_ACCEPT.split(",").sort()).toEqual(
      [".docx", ".jpeg", ".jpg", ".pdf", ".png", ".pptx", ".xlsx"].sort(),
    );
  });

  it("has fixed messages for no answer, 401 and 403 and uses the server's text for a refusal", () => {
    expect(describeAttachmentFailure(undefined)).toMatch(/Cannot reach/);
    expect(describeAttachmentFailure(401)).toMatch(/Sign in/);
    expect(describeAttachmentFailure(403)).toMatch(/rep or an admin/);
    expect(describeAttachmentFailure(422, { detail: "The PDF contains a link." })).toBe(
      "The PDF contains a link.",
    );
  });
});
