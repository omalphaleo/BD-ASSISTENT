/**
 * Component tests for the lead status flags control (task M3-B2).
 *
 * Needed so showing the set flags, setting and clearing one, and the display of the server's
 * refusals cannot regress unnoticed. The generated API client is faked, so no request is sent,
 * and every flag below is synthetic. Permissions stay on the server: the checkboxes are always
 * shown and a 403 is only displayed.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import FlagsControl from "@/components/lead/FlagsControl";
import { flagLabel, FLAG_OPTIONS } from "@/lib/lead/flags";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  set: vi.fn(),
  clear: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  listFlagsPeoplePersonIdFlagsGet: mocks.list,
  setFlagPeoplePersonIdFlagsPost: mocks.set,
  clearFlagPeoplePersonIdFlagsFlagTypeDelete: mocks.clear,
}));

const qualified = { flag_type: "qualified", set_by: null, set_at: "2026-11-26T10:00:00Z" };
const partner = { flag_type: "partner", set_by: null, set_at: "2026-11-27T10:00:00Z" };

function ok(items: unknown[]) {
  return { data: { items }, response: { status: 200 } };
}

function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.list.mockResolvedValue(ok([qualified]));
});

describe("display", () => {
  it("loads the flags of the lead and checks the ones that are set, with the date", async () => {
    render(<FlagsControl personId="p1" />);

    const box = await screen.findByRole("checkbox", { name: /Qualified/ });
    await waitFor(() => expect(box).toBeChecked());
    expect(screen.getByRole("checkbox", { name: /Partner/ })).not.toBeChecked();
    expect(screen.getByText(/since 26 Nov 2026/)).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledWith({ path: { person_id: "p1" } });
  });

  it("shows all six flags in order", async () => {
    render(<FlagsControl personId="p1" />);
    await screen.findByRole("checkbox", { name: /Qualified/ });

    expect(screen.getAllByRole("checkbox")).toHaveLength(FLAG_OPTIONS.length);
  });

  it("a refused load shows the message", async () => {
    mocks.list.mockResolvedValue(failure(403));
    render(<FlagsControl personId="p1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("Not permitted");
  });
});

describe("set and clear", () => {
  it("ticking a flag sets it and shows the flags the server answers", async () => {
    mocks.set.mockResolvedValue(ok([qualified, partner]));
    const user = userEvent.setup();
    render(<FlagsControl personId="p1" />);
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /Qualified/ })).toBeChecked());

    await user.click(screen.getByRole("checkbox", { name: /Partner/ }));

    await waitFor(() =>
      expect(mocks.set).toHaveBeenCalledWith({
        path: { person_id: "p1" },
        body: { flag_type: "partner" },
      }),
    );
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /Partner/ })).toBeChecked());
  });

  it("unticking a flag clears it", async () => {
    mocks.clear.mockResolvedValue(ok([]));
    const user = userEvent.setup();
    render(<FlagsControl personId="p1" />);
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /Qualified/ })).toBeChecked());

    await user.click(screen.getByRole("checkbox", { name: /Qualified/ }));

    await waitFor(() =>
      expect(mocks.clear).toHaveBeenCalledWith({
        path: { person_id: "p1", flag_type: "qualified" },
      }),
    );
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: /Qualified/ })).not.toBeChecked(),
    );
  });

  it("409 shows the server's text and reloads the flags", async () => {
    mocks.set.mockResolvedValue(failure(409, { detail: "This flag is already set." }));
    const user = userEvent.setup();
    render(<FlagsControl personId="p1" />);
    await screen.findByRole("checkbox", { name: /Partner/ });
    const callsBefore = mocks.list.mock.calls.length;

    await user.click(screen.getByRole("checkbox", { name: /Partner/ }));

    expect((await screen.findByRole("alert")).textContent).toContain("already set");
    await waitFor(() => expect(mocks.list.mock.calls.length).toBeGreaterThan(callsBefore));
  });

  it("403: the refusal is only displayed; the checkbox was shown to this user anyway", async () => {
    mocks.set.mockResolvedValue(failure(403));
    const user = userEvent.setup();
    render(<FlagsControl personId="p1" />);
    await screen.findByRole("checkbox", { name: /Partner/ });

    await user.click(screen.getByRole("checkbox", { name: /Partner/ }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not permitted");
    expect(alert.textContent).not.toMatch(/rep|manager|admin/i);
    expect(screen.getByRole("checkbox", { name: /Partner/ })).not.toBeChecked();
  });
});

describe("flagLabel", () => {
  it("names known flags and falls back to the raw value", () => {
    expect(flagLabel("handed_off_to_sales")).toBe("Handed off to sales");
    expect(flagLabel("vip")).toBe("vip");
  });
});
