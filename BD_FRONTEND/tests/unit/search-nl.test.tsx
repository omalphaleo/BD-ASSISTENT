/**
 * Tests for natural-language search on the Leads screen (task M3-A6, plan section 9).
 *
 * Needed so the box's promises cannot regress unnoticed: the sentence is sent through the
 * generated client, interpreted filters only fill the draft (no search runs until the user presses
 * Apply), dropped filter fields are explained without listing unmatched words, and an AI outage
 * shows a plain message while normal search keeps working. The generated client is faked, so no
 * request is sent; the sentences and leads are synthetic.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import NlSearchBox from "@/components/search/NlSearchBox";
import SearchScreen from "@/components/search/SearchScreen";

// SearchScreen's "Add to campaign" uses the router; these tests never click it.
// The screen reads the status tab from the address; these tests open /leads with none.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: "rep" }) }));
import {
  MAX_NL_QUERY_LENGTH,
  describeNlFailure,
  describeNotices,
  interpretQuery,
  isInterpretable,
} from "@/lib/search/nl-search";

// Stand-ins created with vi.hoisted so the vi.mock factory below can use them.
const { searchMock, optionsMock, listSegmentsMock, interpretMock } = vi.hoisted(() => ({
  searchMock: vi.fn(),
  optionsMock: vi.fn(),
  listSegmentsMock: vi.fn(),
  interpretMock: vi.fn(),
}));

vi.mock("@/lib/api/sdk.gen", () => ({
  searchLeadsSearchLeadsPost: searchMock,
  getFilterOptionsSearchFilterOptionsGet: optionsMock,
  listSegmentsSegmentsGet: listSegmentsMock,
  // The screen loads the import picker list on mount; an empty history is enough here.
  // A plain function, not vi.fn(): the suite resets mocks between tests.
  listImportsImportsGet: async () => ({ data: { items: [] }, response: { status: 200 } }),
  createSegmentSegmentsPost: vi.fn(),
  updateSegmentSegmentsSegmentIdPatch: vi.fn(),
  deleteSegmentSegmentsSegmentIdDelete: vi.fn(),
  interpretNlQuerySearchNlInterpretPost: interpretMock,
}));

const SENTENCE = "CFOs at pharma companies in Karnataka";

/** A successful interpretation. */
function interpreted(overrides: Record<string, unknown> = {}) {
  return {
    data: {
      filters: { titles: ["CFO"], industries: ["Pharma"] },
      dropped_fields: [],
      unrecognised_terms: [],
      ...overrides,
    },
    response: { status: 200 },
  };
}

/** An answer with no data, as the generated client returns for an error status. */
function failure(status: number, error: unknown = {}) {
  return { error, response: { status } };
}

beforeEach(() => {
  vi.resetAllMocks();
  searchMock.mockResolvedValue({
    data: { items: [], total: 0, limit: 50, offset: 0 },
    response: { status: 200 },
  });
  optionsMock.mockResolvedValue({
    data: {
      industries: ["Pharma"],
      countries: [],
      states: [],
      cities: [],
      funding_stages: [],
      technologies: [],
      size_bands: ["smb"],
      flags: ["qualified"],
      truncated: [],
    },
  });
  listSegmentsMock.mockResolvedValue({ data: { items: [] }, response: { status: 200 } });
});

describe("nl-search helpers", () => {
  it("accepts a non-blank sentence within the limit and nothing else", () => {
    expect(isInterpretable(SENTENCE)).toBe(true);
    expect(isInterpretable("   ")).toBe(false);
    expect(isInterpretable("")).toBe(false);
    expect(isInterpretable("x".repeat(MAX_NL_QUERY_LENGTH))).toBe(true);
    expect(isInterpretable("x".repeat(MAX_NL_QUERY_LENGTH + 1))).toBe(false);
  });

  it("words each failure in plain language and shows the server's own sentence for 502 and 503", () => {
    expect(describeNlFailure(undefined, {})).toMatch(/could not be reached/);
    expect(describeNlFailure(403, {})).toMatch(/permission/);
    expect(describeNlFailure(422, {})).toMatch(/too long/);
    expect(describeNlFailure(503, { detail: "AI search is unavailable right now." })).toBe(
      "AI search is unavailable right now.",
    );
    expect(describeNlFailure(503, { detail: { nested: true } })).toMatch(/unavailable/);
    expect(describeNlFailure(502, null)).toMatch(/unavailable/);
    expect(describeNlFailure(500, {})).toMatch(/failed/);
  });

  it("only lists fields the server could not apply", () => {
    expect(describeNotices([])).toEqual([]);
    expect(describeNotices(["salary"])).toEqual([
      "Ignored (not a filter you can set this way): salary.",
    ]);
  });

  it("sends the trimmed sentence and returns the draft filters", async () => {
    interpretMock.mockResolvedValue(interpreted({ unrecognised_terms: ["xyz"] }));

    const outcome = await interpretQuery(`  ${SENTENCE}  `);

    expect(interpretMock).toHaveBeenCalledWith({ body: { query: SENTENCE } });
    expect(outcome).toEqual({
      ok: true,
      filters: { titles: ["CFO"], industries: ["Pharma"] },
      droppedFields: [],
      unrecognisedTerms: ["xyz"],
    });
  });

  it("turns an error answer into a message instead of throwing", async () => {
    interpretMock.mockResolvedValue(failure(503, { detail: "AI search is unavailable right now." }));

    const outcome = await interpretQuery(SENTENCE);

    expect(outcome).toEqual({ ok: false, message: "AI search is unavailable right now." });
  });
});

describe("NlSearchBox", () => {
  it("has no Interpret button and shows the example sentence as a placeholder", () => {
    render(<NlSearchBox onInterpreted={vi.fn()} />);

    expect(screen.queryByRole("button", { name: /Interpret/ })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText("CFOs at pharma companies in Karnataka")).toBeInTheDocument();
    expect(screen.getByText("Press Enter to interpret.")).toHaveClass("visually-hidden");
  });

  it("Enter on an empty or whitespace-only box does nothing", async () => {
    const onInterpreted = vi.fn();
    render(<NlSearchBox onInterpreted={onInterpreted} />);
    const box = screen.getByLabelText(/Describe who you are looking for/);

    await userEvent.type(box, "{Enter}");
    await userEvent.type(box, "   {Enter}");

    expect(interpretMock).not.toHaveBeenCalled();
    expect(onInterpreted).not.toHaveBeenCalled();
  });

  it("Enter while an IME composition is in progress does not interpret", () => {
    render(<NlSearchBox onInterpreted={vi.fn()} />);
    const box = screen.getByLabelText(/Describe who you are looking for/);
    fireEvent.change(box, { target: { value: SENTENCE } });

    fireEvent.keyDown(box, { key: "Enter", isComposing: true });

    expect(interpretMock).not.toHaveBeenCalled();
  });

  it("hands over interpreted filters without listing unmatched words", async () => {
    interpretMock.mockResolvedValue(
      interpreted({ dropped_fields: ["salary"], unrecognised_terms: ["underwater"] }),
    );
    const onInterpreted = vi.fn();
    render(<NlSearchBox onInterpreted={onInterpreted} />);

    await userEvent.type(screen.getByLabelText(/Describe who you are looking for/), SENTENCE + "{Enter}");

    await waitFor(() =>
      expect(onInterpreted).toHaveBeenCalledWith({ titles: ["CFO"], industries: ["Pharma"] }),
    );
    expect(screen.getByText(/Filters applied/)).toBeInTheDocument();
    expect(screen.queryByText("Not understood: underwater.")).not.toBeInTheDocument();
    expect(screen.getByText(/Ignored .*: salary\./)).toBeInTheDocument();
  });

  it("shows an alert and loads nothing when the AI is unavailable", async () => {
    interpretMock.mockResolvedValue(failure(503, { detail: "AI search is unavailable right now. You can still use the filters." }));
    const onInterpreted = vi.fn();
    render(<NlSearchBox onInterpreted={onInterpreted} />);

    await userEvent.type(screen.getByLabelText(/Describe who you are looking for/), SENTENCE + "{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent(/unavailable/);
    expect(onInterpreted).not.toHaveBeenCalled();
  });

  it("shows hostile text from the server as text, not markup", async () => {
    interpretMock.mockResolvedValue(
      interpreted({ dropped_fields: ["<img src=x onerror=alert(1)>"] }),
    );
    render(<NlSearchBox onInterpreted={vi.fn()} />);

    await userEvent.type(screen.getByLabelText(/Describe who you are looking for/), SENTENCE + "{Enter}");

    expect(await screen.findByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });
});

describe("NL box on the Leads screen", () => {
  it("applies the interpreted filters at once, without pressing Apply filters", async () => {
    interpretMock.mockResolvedValue(interpreted());
    render(<SearchScreen />);
    await waitFor(() => expect(searchMock).toHaveBeenCalled());
    const callsBefore = searchMock.mock.calls.length;

    await userEvent.type(screen.getByLabelText(/Describe who you are looking for/), SENTENCE + "{Enter}");
    await screen.findByText(/Filters applied/);

    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({
          filters: expect.objectContaining({ titles: ["CFO"], industries: ["Pharma"] }),
        }),
      }),
    );
    expect(searchMock.mock.calls.length).toBeGreaterThan(callsBefore);
  });

  it("keeps normal search working when the AI is unavailable", async () => {
    interpretMock.mockResolvedValue(failure(503, { detail: "AI search is unavailable right now." }));
    render(<SearchScreen />);
    await waitFor(() => expect(searchMock).toHaveBeenCalled());

    await userEvent.type(screen.getByLabelText(/Describe who you are looking for/), SENTENCE + "{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(/unavailable/);

    const callsBefore = searchMock.mock.calls.length;
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(searchMock.mock.calls.length).toBeGreaterThan(callsBefore));
  });
});
