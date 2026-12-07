/**
 * Component tests for the profile and mapping steps of the import wizard (task M2-A2 UI).
 *
 * Needed so the confirm-before-apply profile suggestion, the missing-header fix (D-049), the
 * blocking issues (D-069) and post-save profile creation cannot regress. The generated API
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

  it("any role: the suggestion is opt-in and preserves the import's saved country", async () => {
    mocks.setProfile.mockResolvedValue({ data: {}, response: { status: 200 } });
    const user = userEvent.setup();
    render(
      <MappingStep importId={IMPORT_ID} onDone={vi.fn()} initialCountry="Canada" />,
    ); // role: rep

    expect(await screen.findByText("90% match")).toBeInTheDocument();
    expect(screen.queryByText(/^Profile:/)).toBeNull(); // nothing auto-applied
    expect(screen.queryByLabelText(/Default country/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Use this profile" }));

    await waitFor(() => expect(mocks.setProfile).toHaveBeenCalled());
    expect(mocks.setProfile.mock.calls.at(-1)?.[0].body).toEqual({
      source_profile_id: PROFILE.id,
      default_country: "Canada",
    });
    // The table is reloaded so the profile's saved columns show at once.
    await waitFor(() => expect(mocks.readMapping.mock.calls.length).toBeGreaterThan(1));
  });

  it("the profile button opens choices that are applied when clicked", async () => {
    mocks.setProfile.mockResolvedValue({ data: {}, response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    const openPicker = await screen.findByRole("button", { name: "Use existing profile" });
    await waitFor(() => expect(openPicker).not.toHaveAttribute("aria-disabled"));
    await user.click(openPicker);
    expect(await screen.findByRole("button", { name: PROFILE.name })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: PROFILE.name }));

    await waitFor(() => expect(mocks.setProfile).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(openPicker).toBeEnabled());
    await user.click(openPicker);
    await user.click(await screen.findByRole("button", { name: "No profile (built-in column names)" }));

    await waitFor(() => expect(mocks.setProfile).toHaveBeenCalledTimes(2));
    expect(mocks.setProfile.mock.calls[0][0].body.source_profile_id).toBe(PROFILE.id);
    expect(mocks.setProfile.mock.calls[1][0].body.source_profile_id).toBeNull();
  });

  it("no saved profiles: Use existing profile is aria-disabled with a tooltip and does nothing (T-291)", async () => {
    mocks.profiles.mockResolvedValue({ data: [], response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    const button = await screen.findByRole("button", { name: "Use existing profile" });
    await user.click(button);

    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).toHaveAttribute("title", "No saved profiles yet");
    expect(screen.queryByLabelText("Source profile")).toBeNull();
  });

  it("offers profile creation only after saving, and asks for a name after opting in", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await screen.findByText("Map the columns");

    expect(screen.queryByLabelText("Profile name")).toBeNull();
    expect(screen.queryByRole("button", { name: "Yes, create profile" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save mapping" }));

    expect(await screen.findByText("Would you like to save this mapping as a reusable source profile?")).toBeInTheDocument();
    expect(screen.queryByLabelText("Profile name")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Yes, create profile" }));
    expect(await screen.findByLabelText("Profile name")).toBeInTheDocument();
  });

  it("Not now closes the offer and leaves Continue without Save mapping", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={onDone} />);
    await screen.findByText("Map the columns");
    await user.click(screen.getByRole("button", { name: "Save mapping" }));
    await user.click(await screen.findByRole("button", { name: "Not now" }));

    expect(screen.queryByText("Would you like to save this mapping as a reusable source profile?")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save mapping" })).toBeNull();
    const continueButton = screen.getByRole("button", { name: "Continue" });
    expect(continueButton).toBeEnabled();
    await user.click(continueButton);

    expect(onDone).toHaveBeenCalledOnce();
    expect(mocks.putMapping).toHaveBeenCalledTimes(1);
  });

  it("Save source profile is disabled until a name is typed and a column is mapped", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "Save mapping" }));
    await user.click(await screen.findByRole("button", { name: "Yes, create profile" }));
    const create = await screen.findByRole("button", { name: "Save source profile" });
    expect(create).toBeDisabled();

    await user.type(screen.getByLabelText("Profile name"), "New src");
    expect(create).toBeEnabled();
  });

  it("Save source profile is disabled when no column is mapped", async () => {
    mocks.putMapping.mockResolvedValue({ data: { ...MAPPING, is_saved: true }, response: { status: 200 } });
    mocks.readMapping.mockResolvedValue({
      data: {
        ...MAPPING,
        columns: MAPPING.columns.map((column) => ({ ...column, target_field: null })),
      },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "Save mapping" }));
    await user.click(await screen.findByRole("button", { name: "Yes, create profile" }));
    await user.type(await screen.findByLabelText("Profile name"), "New src");

    expect(screen.getByRole("button", { name: "Save source profile" })).toBeDisabled();
  });

  it("creates a profile after mapping is saved, selects it and enables Use existing profile", async () => {
    mocks.profiles.mockResolvedValue({ data: [], response: { status: 200 } });
    mocks.createProfile.mockResolvedValue({
      data: { id: "33333333-3333-3333-3333-333333333333", name: "New src", layout: "New src" },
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
    const picker = await screen.findByRole("button", { name: "Use existing profile" });
    expect(picker).toHaveAttribute("aria-disabled", "true");
    await user.click(screen.getByRole("button", { name: "Save mapping" }));
    await user.click(await screen.findByRole("button", { name: "Yes, create profile" }));
    await user.type(screen.getByLabelText("Profile name"), "New src");
    await user.click(screen.getByRole("button", { name: "Save source profile" }));

    expect(await screen.findByText("Profile saved: New src")).toBeInTheDocument();
    expect(mocks.createProfile.mock.calls[0][0].body).toEqual({ name: "New src", layout: "New src" });
    // The mapping is saved first, then stored as the profile's defaults.
    expect(mocks.putMapping).toHaveBeenCalled();
    expect(mocks.saveDefault.mock.calls[0][0].body.source_profile_id).toBe("33333333-3333-3333-3333-333333333333");
    await waitFor(() => expect(mocks.setProfile.mock.calls[0][0].body.source_profile_id).toBe("33333333-3333-3333-3333-333333333333"));
    expect(screen.getByRole("button", { name: "Use existing profile" })).not.toHaveAttribute("aria-disabled");
    expect(screen.getByText("New src", { selector: "strong" })).toBeInTheDocument();
  });

  it("a taken profile name shows the server's message under the field and selects nothing", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    mocks.createProfile.mockResolvedValue({
      error: { detail: "A source profile with this name already exists.", code: "duplicate_name" },
      response: { status: 409 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "Save mapping" }));
    await user.click(await screen.findByRole("button", { name: "Yes, create profile" }));
    await user.type(await screen.findByLabelText("Profile name"), "Dup");
    await user.click(screen.getByRole("button", { name: "Save source profile" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
    expect(mocks.setProfile).not.toHaveBeenCalled();
    expect(mocks.putMapping).toHaveBeenCalledTimes(1);
  });

  it("Manage profiles is next to the picker and opens its panel without a create card", async () => {
    mocks.role.value = "admin";
    mocks.listAdmin.mockResolvedValue({ data: [], response: { status: 200 } });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    const manage = await screen.findByRole("button", { name: "Manage profiles" });
    expect(manage.parentElement).toHaveClass("profile-bar-top");
    expect(manage.parentElement).toContainElement(
      screen.getByRole("button", { name: "Use existing profile" }),
    );
    await user.click(manage);

    expect(screen.queryByText("New source profile")).toBeNull();
    expect(await screen.findByText("No source profiles yet.")).toBeInTheDocument();
  });

  it("rep and manager do not see Manage profiles", async () => {
    mocks.role.value = "manager";
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await screen.findByText("Map the columns");

    expect(screen.queryByRole("button", { name: "Manage profiles" })).toBeNull();
  });

  it("does not show an update-mapping action for an already selected profile", async () => {
    mocks.role.value = "manager";
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} initialProfileId={PROFILE.id} />);
    await screen.findByText("Map the columns");

    expect(
      screen.queryByRole("button", { name: "Update this profile with the current mapping" }),
    ).toBeNull();
    expect(mocks.saveDefault).not.toHaveBeenCalled();
  });

  it("with a profile in use: no Save mapping button; Continue saves the mapping and moves on", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={onDone} initialProfileId={PROFILE.id} />);
    await screen.findByText("Map the columns");

    expect(screen.queryByRole("button", { name: "Save mapping" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Continue" }));

    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(mocks.putMapping).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("without a profile: saving opens the create-profile popup", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "Save mapping" }));

    expect(await screen.findByRole("dialog", { name: "Create source profile" })).toBeInTheDocument();
  });

  it("missing mandatory field: Save mapping shows a popup, not the profile offer", async () => {
    mocks.putMapping.mockResolvedValue({
      data: { ...MAPPING, is_saved: true, blocking_issues: ["first_name_not_mapped"] },
      response: { status: 200 },
    });
    const user = userEvent.setup();
    render(<MappingStep importId={IMPORT_ID} onDone={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "Save mapping" }));

    expect(await screen.findByRole("alertdialog")).toHaveTextContent(/No column is mapped to First name/);
    expect(screen.queryByRole("dialog", { name: "Create source profile" })).toBeNull();
    expect(screen.getByRole("button", { name: "OK" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /map it/i })).toBeNull();
    await user.click(screen.getByRole("button", { name: "OK" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Save mapping" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
  });
});
