/**
 * Component tests of the campaign attachment panel (T-218).
 *
 * Needed because both reps and admins use it: the list shows each file as "Not scanned", the
 * limits text appears, upload and remove call the server and refresh the campaign, a read-only viewer sees
 * no buttons and a locked campaign shows a lock note. The API is mocked; no network.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AttachmentsPanel from "@/components/campaigns/AttachmentsPanel";

const mocks = vi.hoisted(() => ({ list: vi.fn(), upload: vi.fn(), remove: vi.fn(), download: vi.fn() }));

vi.mock("@/lib/campaigns/api", () => ({
  listCampaignAttachmentsCampaignsCampaignIdAttachmentsGet: mocks.list,
  uploadCampaignAttachmentCampaignsCampaignIdAttachmentsPost: mocks.upload,
  removeCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDelete: mocks.remove,
  downloadCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDownloadGet: mocks.download,
}));

const file = {
  id: "a1",
  filename: "overview.pdf",
  content_type: "application/pdf",
  size_bytes: 2048,
  sha256: "x",
  scan_status: "not_scanned",
  created_at: "2026-12-07T10:00:00Z",
};
const listing = { items: [file], max_files: 5, max_total_bytes: 10 * 1024 * 1024, editable: true };

describe("AttachmentsPanel", () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset());
    mocks.list.mockResolvedValue({ data: listing });
  });

  it("lists the files as Not scanned and shows the size limit", async () => {
    render(<AttachmentsPanel campaignId="c1" canEdit onChanged={() => {}} />);

    expect(await screen.findByText("overview.pdf")).toBeInTheDocument();
    expect(screen.getByText("Not scanned")).toBeInTheDocument();
    expect(screen.getByText(/10 MB in total/)).toBeInTheDocument();
  });

  it("uploads a file, then refreshes the list and the campaign", async () => {
    mocks.upload.mockResolvedValue({ data: file });
    const onChanged = vi.fn();
    const user = userEvent.setup();
    render(<AttachmentsPanel campaignId="c1" canEdit onChanged={onChanged} />);

    const input = await screen.findByLabelText("Choose a file to attach");
    await user.upload(input, new File(["%PDF-1.4"], "new.pdf", { type: "application/pdf" }));

    expect(mocks.upload).toHaveBeenCalledOnce();
    expect(await screen.findByText(/must approve the campaign again/)).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalled();
  });

  it("shows the server's refusal text for a bad file", async () => {
    mocks.upload.mockResolvedValue({
      error: { detail: "The PDF contains a link, which is not allowed in emails." },
      response: { status: 422 },
    });
    const user = userEvent.setup();
    render(<AttachmentsPanel campaignId="c1" canEdit onChanged={() => {}} />);

    await user.upload(
      await screen.findByLabelText("Choose a file to attach"),
      new File(["x"], "bad.pdf"),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("contains a link");
  });

  it("removes a file and refreshes the campaign", async () => {
    mocks.remove.mockResolvedValue({ response: { ok: true, status: 204 } });
    const onChanged = vi.fn();
    const user = userEvent.setup();
    render(<AttachmentsPanel campaignId="c1" canEdit onChanged={onChanged} />);

    await user.click(await screen.findByRole("button", { name: "Remove" }));

    expect(mocks.remove).toHaveBeenCalledWith({ path: { campaign_id: "c1", attachment_id: "a1" } });
    expect(onChanged).toHaveBeenCalled();
  });

  it("is read-only without edit rights: no upload and no remove", async () => {
    render(<AttachmentsPanel campaignId="c1" canEdit={false} onChanged={() => {}} />);

    await screen.findByText("overview.pdf");
    expect(screen.queryByRole("button", { name: "Upload file" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  });

  it("locks the files of a running campaign and says so", async () => {
    mocks.list.mockResolvedValue({ data: { ...listing, editable: false } });
    render(<AttachmentsPanel campaignId="c1" canEdit onChanged={() => {}} />);

    expect(await screen.findByText(/files are locked/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload file" })).not.toBeInTheDocument();
  });
});
