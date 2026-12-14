/**
 * Component tests for the notes panel and the contact history panel (task M3-B4).
 *
 * Needed so listing and adding notes, the contact lines, the same-account note and the display
 * of the server's refusals cannot regress unnoticed. The generated API client is faked, so no
 * request is sent, and every record below is synthetic. Permissions stay on the server.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ContactHistoryPanel from "@/components/lead/ContactHistoryPanel";
import NotesPanel from "@/components/lead/NotesPanel";

const mocks = vi.hoisted(() => ({
  listNotes: vi.fn(),
  addNote: vi.fn(),
  history: vi.fn(),
  sameAccount: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  listNotesPeoplePersonIdNotesGet: mocks.listNotes,
  addNotePeoplePersonIdNotesPost: mocks.addNote,
  getContactHistoryPeoplePersonIdContactHistoryGet: mocks.history,
  getSameAccountNotePeoplePersonIdSameAccountGet: mocks.sameAccount,
}));

const note = {
  id: "n1",
  author_id: "u1",
  author_email: "rep@x.example",
  body: "Call back in March.",
  created_at: "2026-11-26T10:00:00Z",
};

function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("NotesPanel", () => {
  beforeEach(() => {
    mocks.listNotes.mockResolvedValue({
      data: { items: [note], total: 1, limit: 50, offset: 0 },
      response: { status: 200 },
    });
  });

  it("lists the notes with author and date", async () => {
    render(<NotesPanel personId="p1" />);

    expect(await screen.findByText("Call back in March.")).toBeInTheDocument();
    expect(screen.getByText("rep@x.example · 26 Nov 2026")).toBeInTheDocument();
    expect(mocks.listNotes).toHaveBeenCalledWith({
      path: { person_id: "p1" },
      query: { limit: 50, offset: 0 },
    });
  });

  it("says there are no notes yet", async () => {
    mocks.listNotes.mockResolvedValue({
      data: { items: [], total: 0, limit: 50, offset: 0 },
      response: { status: 200 },
    });
    render(<NotesPanel personId="p1" />);

    expect(await screen.findByText("No notes yet.")).toBeInTheDocument();
  });

  it("adding sends the text, clears the box and refreshes", async () => {
    mocks.addNote.mockResolvedValue({ data: note, response: { status: 201 } });
    const user = userEvent.setup();
    render(<NotesPanel personId="p1" />);
    await screen.findByText("Call back in March.");

    await user.type(screen.getByLabelText("New note"), "Met at the fair");
    await user.click(screen.getByRole("button", { name: "Add note" }));

    await waitFor(() =>
      expect(mocks.addNote).toHaveBeenCalledWith({
        path: { person_id: "p1" },
        body: { body: "Met at the fair" },
      }),
    );
    await waitFor(() => expect(screen.getByLabelText("New note")).toHaveValue(""));
    expect(mocks.listNotes.mock.calls.length).toBeGreaterThan(1);
  });

  it("a blank-note refusal shows the server's text and keeps what was typed", async () => {
    mocks.addNote.mockResolvedValue(failure(422, { detail: "A note must not be empty." }));
    const user = userEvent.setup();
    render(<NotesPanel personId="p1" />);
    await screen.findByText("Call back in March.");

    await user.type(screen.getByLabelText("New note"), "   ");
    await user.click(screen.getByRole("button", { name: "Add note" }));

    expect((await screen.findByRole("alert")).textContent).toContain("A note must not be empty.");
    expect(screen.getByLabelText("New note")).toHaveValue("   ");
  });

  it("a refused load shows the message", async () => {
    mocks.listNotes.mockResolvedValue(failure(403));
    render(<NotesPanel personId="p1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("Not permitted");
  });
});

describe("ContactHistoryPanel", () => {
  const entry = {
    id: "t1",
    channel: "email",
    direction: "outbound",
    status: "sent",
    occurred_at: "2026-11-20T09:00:00Z",
    rep_id: "u2",
    rep_email: "colleague@x.example",
    campaign_id: null,
  };

  function answer(colleagues: unknown[], items: unknown[] = [entry]) {
    mocks.history.mockResolvedValue({
      data: { items, total: items.length, limit: 50, offset: 0 },
      response: { status: 200 },
    });
    mocks.sameAccount.mockResolvedValue({
      data: { company_id: "c1", colleagues },
      response: { status: 200 },
    });
  }

  it("lists the contacts newest first with who made them", async () => {
    answer([]);
    render(<ContactHistoryPanel personId="p1" />);

    expect(
      await screen.findByText("20 Nov 2026 · Email sent by colleague@x.example"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows the same-account note when a colleague is engaging the company", async () => {
    answer([
      { user_id: "u2", email: "colleague@x.example", last_contact_at: entry.occurred_at, people_contacted: 2 },
    ]);
    render(<ContactHistoryPanel personId="p1" />);

    expect((await screen.findByRole("status")).textContent).toBe(
      "colleague@x.example is already engaging this company.",
    );
  });

  it("says there is no contact yet", async () => {
    answer([], []);
    render(<ContactHistoryPanel personId="p1" />);

    expect(await screen.findByText("No contact yet.")).toBeInTheDocument();
  });

  it("a refused load shows the message", async () => {
    mocks.history.mockResolvedValue(failure(404));
    mocks.sameAccount.mockResolvedValue(failure(404));
    render(<ContactHistoryPanel personId="p1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("no longer exists");
  });
});
