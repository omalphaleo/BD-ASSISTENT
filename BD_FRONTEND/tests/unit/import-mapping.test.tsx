/**
 * Component tests for the profile and mapping steps of the import wizard (task M2-A2 UI).
 *
 * Needed so the confirm-before-apply profile suggestion, the missing-header fix (D-049), the
 * blocking issues (D-069) and the admin-only save-as-default cannot regress. The generated API
 * functions and the current user are faked; no request is sent and the data is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MappingStep from "@/components/import/MappingStep";

const mocks = vi.hoisted(() => ({
  profiles: vi.fn(),
  targets: vi.fn(),
  readMapping: vi.fn(),
  putMapping: vi.fn(),
  setProfile: vi.fn(),
  createProfile: vi.fn(),
  listAdmin: vi.fn(),
  saveDefault: vi.fn(),
  role: { value: "rep" },
}));

vi.mock("@/lib/api-client", () => ({}));
vi.mock("@/lib/auth-context", () => ({
  useCurrentUser: () => ({ id: "u", email: "u@example.test", role: mocks.role.value }),
}));
vi.mock("@/lib/api/sdk.gen", () => ({
  listProfileOptionsImportsProfilesGet: mocks.profiles,
  listTargetFieldsImportsTargetFieldsGet: mocks.targets,
  readMappingImportsImportIdMappingGet: mocks.readMapping,
  putMappingImportsImportIdMappingPut: mocks.putMapping,
  setImportProfileImportsImportIdProfilePut: mocks.setProfile,
  createSourceProfileSourceProfilesPost: mocks.createProfile,
  listSourceProfilesSourceProfilesGet: mocks.listAdmin,
  saveAsProfileDefaultImportsImportIdMappingSaveAsDefaultPost: mocks.saveDefault,
}));

const IMPORT_ID = "11111111-1111-1111-1111-111111111111";
const PROFILE = { id: "22222222-2222-2222-2222-222222222222", name: "Apollo export", layout: "apollo" };
const FIELDS = [
  { key: "first_name", label: "First name", group: "person", value_type: "text", required: true },
  { key: "email", label: "Email", group: "email", value_type: "text", required: true },
];
const MAPPING = {
  import_id: IMPORT_ID,
  is_saved: false,
  blocking_issues: [],
  profile_suggestions: [{ source_profile_id: PROFILE.id, name: PROFILE.name, overlap: 0.9 }],
  columns: [
    { column_index: 0, source_header: "Email", target_field: "email", origin: "builtin", is_reassigned: false },
    { column_index: 1, source_header: "", target_field: null, origin: "unmapped", is_reassigned: false },
  ],
};

beforeEach(() => {
  vi.resetAllMocks();
  mocks.role.value = "rep";
  mocks.profiles.mockResolvedValue({ data: [PROFILE], response: { status: 200 } });
  mocks.targets.mockResolvedValue({ data: FIELDS, response: { status: 200 } });
  mocks.readMapping.mockResolvedValue({ data: MAPPING, response: { status: 200 } });
});

describe("ProfileStep", () => {
  it("suggested profile: not applied until clicked, then sent with the trimmed country", async () => {
    mocks.setProfile.mockResolvedValue({ data: {}, response: { status: 200 } });
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<ProfileStep importId={IMPORT_ID} onDone={onDone} />);

    expect(await screen.findByText(/90% of its columns match/)).toBeInTheDocument();
    expect(screen.getByLabelText("Source profile")).toHaveValue(""); // nothing auto-applied
    await user.click(screen.getByRole("button", { name: "Use this profile" }));
    await user.type(screen.getByLabelText("Default country (optional)"), "  India ");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(mocks.setProfile.mock.calls[0][0].body).toEqual({
      source_profile_id: PROFILE.id,
      default_country: "India",
    });
  });

  it("server refusal: shows the fixed message and does not continue", async () => {
    mocks.setProfile.mockResolvedValue({
      error: { detail: "That profile cannot be used.", code: "invalid_profile" },
      response: { status: 409 },
    });
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<ProfileStep importId={IMPORT_ID} onDone={onDone} />);
    await user.click(await screen.findByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("That profile cannot be used.");
    expect(onDone).not.toHaveBeenCalled();
  });
});

/** Opens a column's searchable dropdown, types a search and clicks the matching option. */
async function pickField(
  user: ReturnType<typeof userEvent.setup>,
  column: RegExp,
  search: string,
  option: RegExp,
) {
  await user.click(screen.getByRole("button", { name: column }));
  await user.type(screen.getByRole("searchbox", { name: "Search fields" }), search);
  await user.click(screen.getByRole("option", { name: option }));
}

describe("MappingStep", () => {
  it("headerless column: hinted, can be assigned, and the save body carries the choice", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true, blocking_issues: ["first_name_not_mapped"] },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);

    expect(await screen.findByText(/No header: assign a field/)).toBeInTheDocument();
    await pickField(user, /column 2: \(no header\)/, "first", /^First name/);
    await user.click(screen.getByRole("button", { name: "Save mapping" }));

    await waitFor(() => expect(mocks.putMapping).toHaveBeenCalled());
    expect(mocks.putMapping.mock.calls[0][0].body.columns).toEqual([
      { column_index: 0, target_field: "email" },
      { column_index: 1, target_field: "first_name" },
    ]);
    // The server still reports first name as unmapped here, so the blocking text shows.
    expect(await screen.findByText(/No column is mapped to First name/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
  });

  it("searching narrows the list to matching fields and shows a message when none match", async () => {
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: /column 2: \(no header\)/ }));
    const search = screen.getByRole("searchbox", { name: "Search fields" });

    await user.type(search, "first");
    expect(screen.getByRole("option", { name: /^First name/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /^Email/ })).not.toBeInTheDocument();
    await user.clear(search);
    await user.type(search, "zzzz");
    expect(screen.getByText("No matching field")).toBeInTheDocument();
  });

  it("saved with no blocking issue: Continue is enabled and moves on", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={onDone} />);
    await user.click(await screen.findByRole("button", { name: "Save mapping" }));
    await user.click(await screen.findByRole("button", { name: "Continue" }));

    expect(onDone).toHaveBeenCalled();
  });

  it("same field on two columns: hint shown; server 422 message is displayed on save", async () => {
    mocks.putMapping.mockResolvedValue({
      error: { detail: "A field can be used by one column only.", code: "invalid_mapping" },
      response: { status: 422 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await screen.findByLabelText(/column 2: \(no header\)/);
    await pickField(user, /column 2: \(no header\)/, "email", /^Email/);

    // Both columns that share the field carry the hint.
    expect(screen.getAllByText(/Used by more than one column/)).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Save mapping" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A field can be used by one column only.");
  });

  it("any role: the suggestion is not applied until clicked, then the profile and country are sent", async () => {
    mocks.setProfile.mockResolvedValue({ data: {}, response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />); // role: rep

    expect(await screen.findByText("90% match")).toBeInTheDocument();
    expect(screen.getByLabelText("Source profile")).toHaveValue(""); // nothing auto-applied
    await user.type(screen.getByLabelText(/Default country/), " Canada ");
    await user.click(screen.getByRole("button", { name: "Use this profile" }));

    await waitFor(() => expect(mocks.setProfile).toHaveBeenCalled());
    expect(mocks.setProfile.mock.calls.at(-1)?.[0].body).toEqual({
      source_profile_id: PROFILE.id,
      default_country: "Canada",
    });
    // The table is reloaded so the profile's saved columns show at once.
    await waitFor(() => expect(mocks.readMapping.mock.calls.length).toBeGreaterThan(1));
  });

  it("picking a profile from the dropdown sends it; no profile sends null", async () => {
    mocks.setProfile.mockResolvedValue({ data: {}, response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    const select = await screen.findByLabelText("Source profile");
    await user.selectOptions(select, PROFILE.id);
    await user.selectOptions(select, "");

    expect(mocks.setProfile.mock.calls[0][0].body.source_profile_id).toBe(PROFILE.id);
    expect(mocks.setProfile.mock.calls[1][0].body.source_profile_id).toBeNull();
  });

  it("create new profile: saves the mapping into it, selects it, for a rep", async () => {
    mocks.createProfile.mockResolvedValue({
      data: { id: "33333333-3333-3333-3333-333333333333", name: "New src", layout: "csv" },
      response: { status: 201 },
    });
    mocks.putMapping.mockResolvedValue({ data: { ...MAPPING, is_saved: true }, response: { status: 200 } });
    mocks.saveDefault.mockResolvedValue({
      data: { source_profile_id: "33333333-3333-3333-3333-333333333333", columns_in_defaults: 2 },
      response: { status: 200 },
    });
    mocks.setProfile.mockResolvedValue({ data: {}, response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "+ Create new source profile" }));
    await user.type(screen.getByLabelText("Name"), "New src");
    await user.type(screen.getByLabelText("Layout label"), "csv");
    await user.click(screen.getByRole("button", { name: "Create profile" }));

    expect(await screen.findByText(/Created "New src" and selected it/)).toBeInTheDocument();
    expect(mocks.createProfile.mock.calls[0][0].body).toEqual({ name: "New src", layout: "csv" });
    expect(mocks.saveDefault.mock.calls[0][0].body.source_profile_id).toBe(
      "33333333-3333-3333-3333-333333333333",
    );
    expect(mocks.setProfile.mock.calls[0][0].body.source_profile_id).toBe(
      "33333333-3333-3333-3333-333333333333",
    );
  });

  it("create new profile: a taken name shows the server's message and selects nothing", async () => {
    mocks.createProfile.mockResolvedValue({
      error: { detail: "A source profile with this name already exists.", code: "duplicate_name" },
      response: { status: 409 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "+ Create new source profile" }));
    await user.type(screen.getByLabelText("Name"), "Dup");
    await user.type(screen.getByLabelText("Layout label"), "csv");
    await user.click(screen.getByRole("button", { name: "Create profile" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
    expect(mocks.setProfile).not.toHaveBeenCalled();
  });

  it("create and manage are mutually exclusive, and manage has no create card (admin)", async () => {
    mocks.role.value = "admin";
    mocks.listAdmin.mockResolvedValue({ data: [], response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "+ Create new source profile" }));
    expect(screen.getByRole("button", { name: "Create profile" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Manage profiles" }));

    // Opening Manage closes Create; the old "New source profile" card is not rendered.
    expect(screen.queryByRole("button", { name: "Create profile" })).toBeNull();
    expect(screen.queryByText("New source profile")).toBeNull();
    expect(await screen.findByText("No source profiles yet.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "+ Create new source profile" }));
    expect(screen.queryByText("No source profiles yet.")).toBeNull();
  });

  it("rep and manager do not see Manage profiles", async () => {
    mocks.role.value = "manager";
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await screen.findByText("Map the columns");

    expect(screen.queryByRole("button", { name: "Manage profiles" })).toBeNull();
  });

  it("update profile: a manager saves the mapping as the selected profile's default", async () => {
    mocks.role.value = "manager";
    mocks.putMapping.mockResolvedValue({ data: { ...MAPPING, is_saved: true }, response: { status: 200 } });
    mocks.saveDefault.mockResolvedValue({
      data: { source_profile_id: PROFILE.id, columns_in_defaults: 2 },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} initialProfileId={PROFILE.id} />);
    await user.click(
      await screen.findByRole("button", { name: "Update this profile with the current mapping" }),
    );

    expect(await screen.findByText(/Saved as the profile default \(2 columns\)/)).toBeInTheDocument();
    expect(mocks.saveDefault.mock.calls[0][0].body).toEqual({ source_profile_id: PROFILE.id });
  });
});
