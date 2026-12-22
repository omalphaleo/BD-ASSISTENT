/**
 * Component tests for the upload feedback states of the import upload form (T-636).
 *
 * Needed so the file chip, the success and failure banners and the "Try again" button cannot
 * regress. The generated API functions are faked (no request is sent) and the file is a synthetic
 * in-memory CSV. The host-mode tests pass `onUploaded`, as ImportWizard does.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import UploadWizard from "@/components/import/UploadWizard";

// Stand-ins for the generated calls, created with vi.hoisted so the vi.mock factory can use them.
const { uploadMock, worksheetMock } = vi.hoisted(() => ({
  uploadMock: vi.fn(),
  worksheetMock: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({}));
vi.mock("@/lib/api/sdk.gen", () => ({
  uploadImportFileImportsUploadPost: uploadMock,
  chooseWorksheetImportsImportIdWorksheetPost: worksheetMock,
}));

const UPLOAD = {
  id: "22222222-2222-2222-2222-222222222222",
  filename: "apollo.csv",
  status: "uploaded",
  worksheet: null,
  row_count: 1200,
  size_bytes: 40,
  uploaded_by: null,
  created_at: "2026-11-26T10:00:00Z",
  worksheets: [],
  headers: ["Email"],
};

/** Renders the form in host mode and picks a synthetic file. */
async function pickFile(onUploaded = vi.fn()) {
  const user = userEvent.setup();
  render(<UploadWizard onUploaded={onUploaded} />);
  await user.upload(screen.getByLabelText("CSV or XLSX file"), new File(["Email\na@example.test"], "apollo.csv"));
  return { user, onUploaded };
}

beforeEach(() => vi.resetAllMocks());

describe("UploadWizard feedback", () => {
  it("file chosen: shows the chip with 'ready to upload' and Remove / Choose another file", async () => {
    await pickFile();

    expect(screen.getByText("apollo.csv")).toBeInTheDocument();
    expect(screen.getByText(/ready to upload/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Choose another file" })).toBeInTheDocument();
  });

  it("Upload is disabled with no file and enabled once a file is chosen", async () => {
    const user = userEvent.setup();
    render(<UploadWizard onUploaded={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Upload" })).toBeDisabled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    await user.upload(screen.getByLabelText("CSV or XLSX file"), new File(["x"], "apollo.csv"));
    expect(screen.getByRole("button", { name: "Upload" })).toBeEnabled();
  });

  it("upload succeeds: status banner with name and rows, drop box back to idle, host told", async () => {
    uploadMock.mockResolvedValue({ data: UPLOAD, response: { status: 201 } });
    const { user, onUploaded } = await pickFile();
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Upload complete. apollo.csv (1,200 rows) was uploaded.",
    );
    expect(onUploaded).toHaveBeenCalledWith(UPLOAD);
    expect(screen.getByText("Drag a file here or click to browse")).toBeInTheDocument();
  });

  it("upload fails: red alert with the API's reason, file stays, button says Try again", async () => {
    uploadMock.mockResolvedValue({
      error: { detail: "File type not supported." },
      response: { status: 415 },
    });
    const { user, onUploaded } = await pickFile();
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Upload failed.");
    expect(screen.getByText("apollo.csv")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(onUploaded).not.toHaveBeenCalled();
  });
});
