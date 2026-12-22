/**
 * Component tests for the import page host, ImportRunner, and the upload hand-off (task M2-A4 UI).
 *
 * Needed so resume after a refresh picks the right screen from the import's status, the
 * "Leave without importing" link is shown only before the import starts, and a finished upload
 * stays on the Upload page and highlights its history row (T-636). Child steps and the generated
 * client are faked.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ImportRunner from "@/components/import/ImportRunner";
import ImportWizard from "@/components/import/ImportWizard";

const mocks = vi.hoisted(() => ({ status: vi.fn(), push: vi.fn(), role: { value: "admin" } }));

vi.mock("@/lib/api-client", () => ({}));
vi.mock("@/lib/api/sdk.gen", () => ({ getImportStatusImportsImportIdGet: mocks.status }));
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ role: mocks.role.value }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }) }));
// The runner passes the "Leave without importing" link to each step as `leave`, and the real
// steps render it in their own action row; these stand-ins render it the same way.
vi.mock("@/components/import/MappingStep", () => ({
  default: ({ onDone, leave }: { onDone: () => void; leave: ReactNode }) => (
    <div>
      <button onClick={onDone}>mapping step</button>
      {leave}
    </div>
  ),
}));
vi.mock("@/components/import/PreviewStep", () => ({
  default: ({ onStarted, leave }: { onStarted: () => void; leave: ReactNode }) => (
    <div>
      <button onClick={onStarted}>preview step</button>
      {leave}
    </div>
  ),
}));
vi.mock("@/components/import/ImportProgress", () => ({
  default: ({ canAssign }: { canAssign: boolean }) => <div>progress view {String(canAssign)}</div>,
}));
// ImportWizard also shows the upload history, which loads through the generated client; it is
// not under test here, and an unmocked client call would be an unhandled rejection.
// The stand-in shows which row the host asked it to highlight.
vi.mock("@/components/import/ImportHistory", () => ({
  default: ({ highlightId }: { highlightId?: string | null }) => (
    <div>upload history {highlightId ?? "no highlight"}</div>
  ),
}));
// The real form calls `onUploaded` (not `onReady`) when it is hosted by ImportWizard (T-636).
vi.mock("@/components/import/UploadWizard", () => ({
  default: ({ onUploaded }: { onUploaded: (upload: { id: string }) => void }) => (
    <button onClick={() => onUploaded({ id: "new-import" })}>upload done</button>
  ),
}));

/** An import as the status call returns it. */
function importWith(status: string, extra: Record<string, unknown> = {}) {
  return { data: { id: "i", status, filename: "leads.csv", worksheet: null, ...extra }, response: { status: 200 } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.role.value = "admin";
});

describe("ImportRunner", () => {
  it("an import not started yet reopens the wizard and offers to leave", async () => {
    mocks.status.mockResolvedValue(importWith("mapping"));
    render(<ImportRunner importId="i" />);

    expect(await screen.findByText("mapping step")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Leave without importing" })).toHaveAttribute(
      "href",
      "/leads/import",
    );
  });

  it("moves through the steps and to progress once the import starts", async () => {
    mocks.status.mockResolvedValue(importWith("uploaded"));
    const user = userEvent.setup();
    render(<ImportRunner importId="i" />);

    await user.click(await screen.findByText("mapping step"));
    await user.click(await screen.findByText("preview step"));

    expect(screen.getByText("progress view true")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Leave without importing" })).not.toBeInTheDocument();
  });

  it.each(["processing", "completed", "failed"])("a %s import opens the progress view", async (status) => {
    mocks.status.mockResolvedValue(importWith(status));
    render(<ImportRunner importId="i" />);

    expect(await screen.findByText("progress view true")).toBeInTheDocument();
  });

  it("a rep gets the progress view without the owner assignment", async () => {
    mocks.role.value = "rep";
    mocks.status.mockResolvedValue(importWith("completed"));
    render(<ImportRunner importId="i" />);

    expect(await screen.findByText("progress view false")).toBeInTheDocument();
  });

  it("a workbook with no chosen worksheet asks for a new upload", async () => {
    mocks.status.mockResolvedValue(importWith("uploaded", { filename: "leads.xlsx" }));
    render(<ImportRunner importId="i" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Upload the file again");
    expect(screen.queryByText("mapping step")).not.toBeInTheDocument();
  });

  it("an import that cannot be loaded shows the server's message and a way back", async () => {
    mocks.status.mockResolvedValue({ error: { detail: "Import not found" }, response: { status: 404 } });
    render(<ImportRunner importId="missing" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Import not found");
    expect(screen.getByRole("link", { name: "Back to import" })).toBeInTheDocument();
  });
});

describe("ImportWizard", () => {
  it("a finished upload stays on the Upload page and highlights its history row", async () => {
    const user = userEvent.setup();
    render(<ImportWizard />);
    expect(screen.getByText("upload history no highlight")).toBeInTheDocument();

    await user.click(screen.getByText("upload done"));

    // Since T-636 the page no longer jumps to the import: the new row is highlighted in the history.
    expect(mocks.push).not.toHaveBeenCalled();
    expect(screen.getByText("upload history new-import")).toBeInTheDocument();
  });
});
