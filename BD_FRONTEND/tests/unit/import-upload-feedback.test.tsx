/**
 * Component tests for the upload feedback states of the import upload form (T-636).
 *
 * Needed so the two states of the upload box (T-679), the success and failure banners and the
 * "Try again" button cannot regress. The generated API functions are faked (no request is sent) and the file is a synthetic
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
  it("no file: blue box with title, hint, types and 'Choose file'; Upload disabled", () => {
    const { container } = render(<UploadWizard onUploaded={vi.fn()} />);

    expect(container.querySelector(".upload-box-empty")).toBeInTheDocument();
    for (const text of ["Upload your file", "Drag and drop your file here, or click to browse", "CSV or XLSX"]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "Choose file" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Upload" })).toBeDisabled();
  });

  it("blue box: a click on the box or its button opens the picker exactly once", async () => {
    const user = userEvent.setup();
    render(<UploadWizard onUploaded={vi.fn()} />);
    const picker = vi.spyOn(screen.getByLabelText("CSV or XLSX file"), "click");

    await user.click(screen.getByText("Upload your file"));
    expect(picker).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Choose file" }));
    expect(picker).toHaveBeenCalledTimes(2);
  });

  it("green box: only the buttons react to a click", async () => {
    const { user } = await pickFile();
    const picker = vi.spyOn(screen.getByLabelText("CSV or XLSX file"), "click");

    await user.click(screen.getByText("apollo.csv"));
    expect(picker).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Choose another file" }));
    expect(picker).toHaveBeenCalledTimes(1);
  });

  it("Remove: back to the blue state, and the same file can be chosen again", async () => {
    const { user } = await pickFile();
    await user.click(screen.getByRole("button", { name: "Remove" }));

    expect(screen.getByRole("button", { name: "Choose file" })).toHaveFocus();
    expect(screen.queryByText("apollo.csv")).not.toBeInTheDocument();
    const input = screen.getByLabelText<HTMLInputElement>("CSV or XLSX file");
    expect(input.value).toBe("");
    await user.upload(input, new File(["Email\na@example.test"], "apollo.csv"));
    expect(screen.getByText("apollo.csv")).toBeInTheDocument();
  });

  it("while uploading: progress bar shown and the box buttons are disabled", async () => {
    uploadMock.mockReturnValue(new Promise(() => {})); // never answers: stays uploading
    const { user } = await pickFile();
    await user.click(screen.getByRole("button", { name: "Upload" }));

    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Choose another file" })).toBeDisabled();
  });

  it("file chosen: green box with 'Ready to upload' and Remove / Choose another file", async () => {
    await pickFile();

    expect(screen.getByText("apollo.csv")).toBeInTheDocument();
    expect(screen.getByText(/Ready to upload/)).toBeInTheDocument();
    expect(document.querySelector(".upload-box-ready")).toBeInTheDocument();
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
    expect(screen.getByText("Upload your file")).toBeInTheDocument();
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
    // A refused file is never drawn green, and the words say so.
    expect(document.querySelector(".upload-box-ready")).not.toBeInTheDocument();
    expect(document.querySelector(".upload-box-error")).toBeInTheDocument();
    expect(screen.getByText(/Not uploaded/)).toBeInTheDocument();
    expect(onUploaded).not.toHaveBeenCalled();
  });
});
