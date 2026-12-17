/**
 * Component tests for the Voice, Profiles and Structures screens (task M4-A5, D-085, D-112, D-113).
 *
 * Needed so the admin editors (per-field AI assist, send only what changed, restore default with a
 * confirm step, the server's 422 and 403 messages), the read-only layout for reps and managers and
 * the on-demand version history cannot regress unnoticed. The generated API client and the
 * signed-in user are faked, so no request is sent; all content is synthetic. Permissions and
 * content rules stay on the server: the role only decides which layout is drawn.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ProfilesScreen from "@/components/content/ProfilesScreen";
import StructuresScreen from "@/components/content/StructuresScreen";
import VoiceScreen from "@/components/content/VoiceScreen";

const mocks = vi.hoisted(() => ({
  role: "admin",
  getVoice: vi.fn(),
  getCompany: vi.fn(), // the Company details card of the Structures page (T-526)
  updateVoice: vi.fn(),
  restoreVoice: vi.fn(),
  assist: vi.fn(),
  voiceVersions: vi.fn(),
  listSizes: vi.fn(),
  updateSize: vi.fn(),
  restoreSize: vi.fn(),
  sizeVersions: vi.fn(),
  listIndustries: vi.fn(),
  updateIndustry: vi.fn(),
  restoreIndustry: vi.fn(),
  industryVersions: vi.fn(),
  listStructures: vi.fn(),
  updateStructure: vi.fn(),
  restoreStructure: vi.fn(),
  structureVersions: vi.fn(),
  restoreVoiceVersion: vi.fn(),
  restoreSizeVersion: vi.fn(),
  restoreIndustryVersion: vi.fn(),
  restoreStructureVersion: vi.fn(),
}));

vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: mocks.role }) }));
vi.mock("@/lib/content/api", () => ({
  aiAssistSectionContentAiAssistSectionPost: mocks.assist,
  getVoiceContentVoiceGet: mocks.getVoice,
  getCompanyProfileContentCompanyProfileGet: mocks.getCompany,
  updateVoiceContentVoicePatch: mocks.updateVoice,
  restoreVoiceDefaultContentVoiceRestoreDefaultPost: mocks.restoreVoice,
  getVoiceVersionsContentVoiceVersionsGet: mocks.voiceVersions,
  listSizeProfilesContentProfilesSizeGet: mocks.listSizes,
  updateSizeProfileContentProfilesSizeKeyPatch: mocks.updateSize,
  restoreSizeProfileDefaultContentProfilesSizeKeyRestoreDefaultPost: mocks.restoreSize,
  getSizeProfileVersionsContentProfilesSizeKeyVersionsGet: mocks.sizeVersions,
  listIndustryProfilesContentProfilesIndustryGet: mocks.listIndustries,
  updateIndustryProfileContentProfilesIndustryKeyPatch: mocks.updateIndustry,
  restoreIndustryProfileDefaultContentProfilesIndustryKeyRestoreDefaultPost: mocks.restoreIndustry,
  getIndustryProfileVersionsContentProfilesIndustryKeyVersionsGet: mocks.industryVersions,
  listStructuresContentStructuresGet: mocks.listStructures,
  updateStructureContentStructuresStepPatch: mocks.updateStructure,
  restoreStructureDefaultContentStructuresStepRestoreDefaultPost: mocks.restoreStructure,
  getStructureVersionsContentStructuresStepVersionsGet: mocks.structureVersions,
  restoreVoiceVersionContentVoiceVersionsVersionNumberRestorePost: mocks.restoreVoiceVersion,
  restoreSizeProfileVersionContentProfilesSizeKeyVersionsVersionNumberRestorePost:
    mocks.restoreSizeVersion,
  restoreIndustryProfileVersionContentProfilesIndustryKeyVersionsVersionNumberRestorePost:
    mocks.restoreIndustryVersion,
  restoreStructureVersionContentStructuresStepVersionsVersionNumberRestorePost:
    mocks.restoreStructureVersion,
}));

const ok = (data: unknown) => ({ data, response: { status: 200 } });
const failure = (status: number, error: unknown = {}) => ({ error, response: { status } });

const voice = {
  id: "v1",
  company_description: "Alphaleo is a Salesforce partner.",
  differentiator: "",
  tone: "clear, practical",
  banned_words: ["guarantee", "100%"],
  updated_by: null,
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};
const texts = { pain_points: "Slow reporting", offerings: "", tone: "", avoid: "", example_phrases: "" };
const sizeProfile = {
  ...texts,
  id: "p1",
  key: "smb",
  name: "SMB",
  min_employees: 1,
  max_employees: 200,
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};
const enterprise = { ...sizeProfile, id: "p2", key: "enterprise", name: "Enterprise", min_employees: 1001, max_employees: null };
const industryProfile = {
  ...texts,
  id: "i1",
  key: "general",
  name: "General",
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
};
const structure = {
  id: "s1",
  step: "first_email",
  name: "First email",
  min_words: 80,
  max_words: 120,
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
  sections: [
    { name: "subject", position: 1, kind: "ai", content: "Write a subject.", max_chars: 60, is_optional: false },
    { name: "greeting", position: 2, kind: "fixed", content: "Hi {first_name},", max_chars: null, is_optional: false },
    { name: "footer", position: 3, kind: "fixed", content: "Reply with 'unsubscribe' to opt out.", max_chars: null, is_optional: false },
  ],
};
const versions = {
  total: 1,
  versions: [
    { version_number: 2, created_by: null, created_at: "2026-11-29T14:02:00Z", snapshot: { tone: "warm", banned_words: ["guarantee"] } },
  ],
};

// Newest first, like the API: v3 is live, v1 and v2 can be restored.
const threeVersions = {
  total: 3,
  current_version: 3,
  versions: [
    { version_number: 3, created_by: null, created_at: "2026-11-29T16:00:00Z", snapshot: { tone: "third" } },
    { version_number: 2, created_by: null, created_at: "2026-11-29T14:02:00Z", snapshot: { tone: "second" } },
    { version_number: 1, created_by: null, created_at: "2026-11-29T10:00:00Z", snapshot: { tone: "first" } },
  ],
};

beforeEach(() => {
  vi.resetAllMocks();
  mocks.role = "admin";
  mocks.getVoice.mockResolvedValue(ok(voice));
  mocks.getCompany.mockResolvedValue(
    ok({
      website: "https://alphaleo.tech/",
      linkedin_url: "https://www.linkedin.com/company/alphaleo/home/",
      logo_url: "",
      location: "Hyderabad, Telangana",
      tagline: "",
      default_title: "",
      version: 0,
    }),
  );
  mocks.voiceVersions.mockResolvedValue(ok(versions));
  mocks.listSizes.mockResolvedValue(ok({ profiles: [sizeProfile, enterprise] }));
  mocks.listIndustries.mockResolvedValue(ok({ profiles: [industryProfile] }));
  mocks.sizeVersions.mockResolvedValue(ok(versions));
  mocks.industryVersions.mockResolvedValue(ok(versions));
  mocks.listStructures.mockResolvedValue(ok({ structures: [structure] }));
  mocks.structureVersions.mockResolvedValue(ok({ total: 0, versions: [] }));
});

describe("Voice screen", () => {
  it("saves only that field and keeps its Save button disabled until the field changes", async () => {
    const user = userEvent.setup();
    mocks.updateVoice.mockResolvedValue(ok({ ...voice, tone: "warm" }));
    render(<VoiceScreen />);
    const save = await screen.findByRole("button", { name: "Save Tone" });
    expect(save).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save Differentiator" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Edit Tone" }));
    const tone = screen.getByLabelText("Tone");
    await user.clear(tone);
    await user.type(tone, "warm");
    await user.click(save);

    await waitFor(() => expect(mocks.updateVoice).toHaveBeenCalledWith({ body: { tone: "warm" } }));
    expect(await screen.findByRole("status")).toHaveTextContent("Tone saved.");
    expect(screen.getByRole("button", { name: "Save Tone" })).toBeDisabled();
  });

  it("a field is read-only until its Edit is clicked, and Cancel puts the saved text back", async () => {
    const user = userEvent.setup();
    render(<VoiceScreen />);
    const tone = await screen.findByLabelText("Tone");
    expect(tone).toHaveAttribute("readonly");

    await user.click(screen.getByRole("button", { name: "Edit Tone" }));
    expect(tone).not.toHaveAttribute("readonly");
    await user.type(tone, "!");
    expect(screen.getByRole("button", { name: "Save Tone" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Cancel editing Tone" }));

    expect(tone).toHaveAttribute("readonly");
    expect(tone).toHaveValue(voice.tone);
    expect(screen.getByRole("button", { name: "Save Tone" })).toBeDisabled();
  });

  it("each of the four fields has its own AI assist button and no shared bar", async () => {
    render(<VoiceScreen />);
    await screen.findByRole("button", { name: "Save Tone" });

    for (const [label, editLabel] of [
      ["Company description", "Company description"],
      ["Differentiator", "Differentiator"],
      ["Tone", "Tone"],
      ["Banned words and phrases", "Banned words and phrases (one per line)"],
    ]) {
      const aiButton = screen.getByRole("button", { name: `AI assist for ${label}` });
      const editButton = screen.getByRole("button", { name: `Edit ${editLabel}` });
      expect(aiButton).toBeInTheDocument();
      expect(aiButton.compareDocumentPosition(editButton)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    }
    expect(screen.getAllByRole("button", { name: /^AI assist for/ })).toHaveLength(4);
  });

  it("AI assist on Tone opens its own box, fills only Tone, and Save sends only Tone", async () => {
    const user = userEvent.setup();
    mocks.assist.mockResolvedValue(ok({ generated_values: { tone: "Warm and plain." } }));
    mocks.updateVoice.mockResolvedValue(ok({ ...voice, tone: "Warm and plain." }));
    render(<VoiceScreen />);

    await user.click(await screen.findByRole("button", { name: "AI assist for Tone" }));
    expect(screen.queryByLabelText("Keywords or instructions for Differentiator")).toBeNull();
    await user.type(screen.getByLabelText("Keywords or instructions for Tone"), "warm, plain");
    await user.click(screen.getByRole("button", { name: "Generate Tone" }));

    await waitFor(() => expect(screen.getByLabelText("Tone")).toHaveValue("Warm and plain."));
    expect(mocks.assist.mock.calls[0][0].body).toMatchObject({
      section: "voice",
      instruction: "warm, plain",
      target_fields: ["tone"],
    });
    await user.click(screen.getByRole("button", { name: "Save Tone" }));
    await waitFor(() =>
      expect(mocks.updateVoice).toHaveBeenCalledWith({ body: { tone: "Warm and plain." } }),
    );
  });

  it("sends the banned words as a cleaned list", async () => {
    const user = userEvent.setup();
    mocks.updateVoice.mockResolvedValue(ok(voice));
    render(<VoiceScreen />);
    const box = await screen.findByLabelText(/^Banned words and phrases/);

    await user.click(screen.getByRole("button", { name: "Edit Banned words and phrases (one per line)" }));
    await user.clear(box);
    await user.type(box, "risk free,{Enter}100%");
    await user.click(screen.getByRole("button", { name: "Save Banned words and phrases (one per line)" }));

    await waitFor(() =>
      expect(mocks.updateVoice).toHaveBeenCalledWith({ body: { banned_words: ["risk free", "100%"] } }),
    );
  });

  it("restores the default only after the confirmation click", async () => {
    const user = userEvent.setup();
    mocks.restoreVoice.mockResolvedValue(ok({ ...voice, tone: "" }));
    render(<VoiceScreen />);

    await user.click(await screen.findByRole("button", { name: "Restore default voice" }));
    expect(mocks.restoreVoice).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Keep current wording" }));
    expect(mocks.restoreVoice).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Restore default voice" }));
    await user.click(screen.getByRole("button", { name: "Confirm restore" }));

    await waitFor(() => expect(mocks.restoreVoice).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole("status")).toHaveTextContent("restored");
  });

  it("shows the server's 403 refusal", async () => {
    const user = userEvent.setup();
    mocks.updateVoice.mockResolvedValue(failure(403));
    render(<VoiceScreen />);
    const tone = await screen.findByLabelText("Tone");

    await user.click(screen.getByRole("button", { name: "Edit Tone" }));
    await user.type(tone, "!");
    await user.click(screen.getByRole("button", { name: "Save Tone" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("only an admin");
  });

  it("shows plain text and no editor or restore button to a rep", async () => {
    mocks.role = "rep";
    render(<VoiceScreen />);

    expect(await screen.findByText("Alphaleo is a Salesforce partner.")).toBeInTheDocument();
    expect(screen.getByText("guarantee")).toBeInTheDocument(); // banned words are pills
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restore/ })).not.toBeInTheDocument();
  });

  it("loads the history only when it is opened and shows version, date and values", async () => {
    const user = userEvent.setup();
    render(<VoiceScreen />);
    await screen.findByRole("button", { name: "Show history" });
    expect(mocks.voiceVersions).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Show history" }));

    expect(await screen.findByText("v2")).toBeInTheDocument();
    expect(screen.getByText(/29 Nov 2026, 7:32 PM IST/)).toBeInTheDocument();
    expect(screen.getByText("warm")).toBeInTheDocument();
  });

  it("lets an admin restore an earlier version (V1) after the confirmation click", async () => {
    const user = userEvent.setup();
    mocks.voiceVersions.mockResolvedValue(ok(threeVersions));
    mocks.restoreVoiceVersion.mockResolvedValue(ok({ ...voice, tone: "first" }));
    render(<VoiceScreen />);

    await user.click(await screen.findByRole("button", { name: "Show history" }));
    // The newest version is live, so it only says "Current"; older ones offer a restore.
    expect(await screen.findByText("Current")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restore v3" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Restore v1" }));
    expect(mocks.restoreVoiceVersion).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Confirm restore v1" }));

    await waitFor(() =>
      expect(mocks.restoreVoiceVersion).toHaveBeenCalledWith({ path: { version_number: 1 } }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent("Voice restored to v1.");
  });

  it("offers no version restore to a rep", async () => {
    const user = userEvent.setup();
    mocks.role = "rep";
    mocks.voiceVersions.mockResolvedValue(ok(threeVersions));
    render(<VoiceScreen />);

    await user.click(await screen.findByRole("button", { name: "Show history" }));

    expect(await screen.findByText("v3")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restore v/ })).not.toBeInTheDocument();
  });
});

describe("Profiles screen", () => {
  it("lists both kinds with the size ranges in words", async () => {
    render(<ProfilesScreen />);

    expect(await screen.findByText("Leads with 1 to 200 employees.")).toBeInTheDocument();
    expect(screen.getByText("Leads with more than 1,000 employees.")).toBeInTheDocument();
    expect(await screen.findByText(/no profile of its own/)).toBeInTheDocument();
  });

  it("saves one profile with only its changed text", async () => {
    const user = userEvent.setup();
    mocks.updateSize.mockResolvedValue(ok({ ...sizeProfile, tone: "friendly" }));
    render(<ProfilesScreen />);
    await user.click(await screen.findByRole("button", { name: /SMB/ })); // rows start closed
    const form = await screen.findByRole("form", { name: "Edit SMB" });

    await user.click(within(form).getByRole("button", { name: "Edit Tone and formality" }));
    await user.type(within(form).getByLabelText("Tone and formality"), "friendly");
    await user.click(within(form).getByRole("button", { name: "Save Tone and formality" }));

    await waitFor(() =>
      expect(mocks.updateSize).toHaveBeenCalledWith({ path: { key: "smb" }, body: { tone: "friendly" } }),
    );
  });

  it("shows AI assist, Edit and Save on each field for every size and industry profile", async () => {
    const user = userEvent.setup();
    render(<ProfilesScreen />);
    const fields = [
      "Typical pain points",
      "Offerings to lead with",
      "Tone and formality",
      "Things to avoid",
      "Example phrases",
    ];

    for (const [profileName, heading] of [
      ["SMB", /SMB/],
      ["Enterprise", /Enterprise/],
      ["General", /General/],
    ] as const) {
      await user.click(await screen.findByRole("button", { name: heading }));
      const form = await screen.findByRole("form", { name: `Edit ${profileName}` });
      for (const field of fields) {
        const aiButton = within(form).getByRole("button", { name: `AI assist for ${field}` });
        const editButton = within(form).getByRole("button", { name: `Edit ${field}` });
        expect(aiButton).toBeInTheDocument();
        expect(aiButton.compareDocumentPosition(editButton)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        expect(within(form).getByRole("button", { name: `Save ${field}` })).toBeInTheDocument();
      }
    }
  });

  it("generates one profile field at a time and saves only that field", async () => {
    const user = userEvent.setup();
    mocks.assist.mockResolvedValue(ok({ generated_values: { pain_points: "Clear reporting challenges" } }));
    mocks.updateSize.mockResolvedValue(
      ok({ ...sizeProfile, pain_points: "Clear reporting challenges" }),
    );
    render(<ProfilesScreen />);
    await user.click(await screen.findByRole("button", { name: /SMB/ }));
    const form = await screen.findByRole("form", { name: "Edit SMB" });

    await user.click(within(form).getByRole("button", { name: "AI assist for Typical pain points" }));
    await user.type(
      within(form).getByLabelText("Keywords or instructions for Typical pain points"),
      "make specific",
    );
    await user.click(within(form).getByRole("button", { name: "Generate Typical pain points" }));
    await waitFor(() =>
      expect(within(form).getByLabelText("Typical pain points")).toHaveValue(
        "Clear reporting challenges",
      ),
    );
    expect(mocks.assist.mock.calls[0][0].body).toMatchObject({
      section: "segment_profile",
      instruction: "make specific",
      target_fields: ["pain_points"],
      current_values: { pain_points: "Slow reporting" },
      context: { segment: "SMB (Leads with 1 to 200 employees.)" },
    });

    await user.click(within(form).getByRole("button", { name: "Save Typical pain points" }));
    await waitFor(() =>
      expect(mocks.updateSize).toHaveBeenCalledWith({
        path: { key: "smb" },
        body: { pain_points: "Clear reporting challenges" },
      }),
    );
  });

  it("restores an industry profile after confirmation", async () => {
    const user = userEvent.setup();
    mocks.restoreIndustry.mockResolvedValue(ok(industryProfile));
    render(<ProfilesScreen />);

    await user.click(await screen.findByRole("button", { name: /General/ })); // rows start closed
    await user.click(await screen.findByRole("button", { name: "Restore default for General" }));
    await user.click(screen.getByRole("button", { name: "Confirm restore" }));

    await waitFor(() => expect(mocks.restoreIndustry).toHaveBeenCalledWith({ path: { key: "general" } }));
  });

  it("shows read-only text and no forms to a manager", async () => {
    mocks.role = "manager";
    const user = userEvent.setup();
    render(<ProfilesScreen />);
    await user.click(await screen.findByRole("button", { name: /SMB/ })); // rows start closed

    expect((await screen.findAllByText("Slow reporting")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});

/** Opens one section row of an opened structure card (rows start collapsed, T-279). */
async function openSection(
  user: ReturnType<typeof userEvent.setup>,
  form: HTMLElement,
  name: string,
) {
  await user.click(within(form).getByRole("button", { name: new RegExp(`^${name}`, "i") }));
}

describe("Structures screen", () => {
  it("lists each section with who writes it", async () => {
    const user = userEvent.setup();
    render(<StructuresScreen />);

    expect(await screen.findByText("First email")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /First email/ })); // cards start closed
    const form = await screen.findByRole("form", { name: "Edit First email" });
    await openSection(user, form, "subject");
    // An admin edits the instruction in an always-editable box (T-279), not as plain text.
    expect(within(form).getByLabelText("Instruction to the AI for subject")).toHaveValue(
      "Write a subject.",
    );
    expect(screen.getAllByText("Default").length).toBe(2);
  });

  it("shows a rep the instruction to the AI as plain text", async () => {
    mocks.role = "rep";
    const user = userEvent.setup();
    render(<StructuresScreen />);

    await user.click(await screen.findByRole("button", { name: /First email/ }));
    const form = await screen.findByRole("form", { name: "Edit First email" });
    await openSection(user, form, "subject");
    expect(screen.getByText(/Instruction to the AI: Write a subject\./)).toBeInTheDocument();
    // Scoped to the structure: the Company details card above it also has (disabled) boxes.
    expect(within(form).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("sends only the changed word limit, fixed text and AI limit", async () => {
    const user = userEvent.setup();
    mocks.updateStructure.mockResolvedValue(ok(structure));
    render(<StructuresScreen />);
    await user.click(await screen.findByRole("button", { name: /First email/ })); // cards start closed
    const form = await screen.findByRole("form", { name: "Edit First email" });
    // No Edit button: the fields are editable as soon as the card is open (T-279).

    const max = within(form).getByLabelText("Maximum words");
    await user.clear(max);
    await user.type(max, "110");
    await openSection(user, form, "greeting");
    await openSection(user, form, "subject");
    const greeting = within(form).getByLabelText("Text of greeting");
    await user.clear(greeting);
    await user.type(greeting, "Hello there,");
    const limit = within(form).getByLabelText(/Character limit of subject/);
    await user.clear(limit);
    await user.type(limit, "50");
    await user.click(within(form).getByRole("button", { name: "Save First email" }));

    await waitFor(() =>
      expect(mocks.updateStructure).toHaveBeenCalledWith({
        path: { step: "first_email" },
        body: {
          max_words: 110,
          sections: [
            { name: "subject", max_chars: 50 },
            { name: "greeting", content: "Hello there," },
          ],
        },
      }),
    );
  });

  it("shows the server's 422 text, for example the footer rule", async () => {
    const user = userEvent.setup();
    mocks.updateStructure.mockResolvedValue(
      failure(422, { detail: "The footer must keep the unsubscribe line." }),
    );
    render(<StructuresScreen />);
    await user.click(await screen.findByRole("button", { name: /First email/ })); // cards start closed
    const form = await screen.findByRole("form", { name: "Edit First email" });
    await openSection(user, form, "footer");
    const footer = within(form).getByLabelText("Text of footer");
    await user.clear(footer);
    await user.type(footer, "Goodbye");
    await user.click(within(form).getByRole("button", { name: "Save First email" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Not saved: The footer must keep the unsubscribe line.",
    );
  });

  it("refuses a limit that is not a whole number without calling the server", async () => {
    const user = userEvent.setup();
    render(<StructuresScreen />);
    await user.click(await screen.findByRole("button", { name: /First email/ })); // cards start closed
    const form = await screen.findByRole("form", { name: "Edit First email" });
    const max = within(form).getByLabelText("Maximum words");
    await user.clear(max);
    await user.type(max, "many");
    await user.click(within(form).getByRole("button", { name: "Save First email" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent("whole numbers above zero");
    expect(mocks.updateStructure).not.toHaveBeenCalled();
  });

  it("shows the fixed text and the length as plain text, with no inputs, to a rep", async () => {
    mocks.role = "rep";
    const user = userEvent.setup();
    render(<StructuresScreen />);

    // The closed header already shows the limit as a badge; open the card for the full text.
    expect(await screen.findByText("80–120 words")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /First email/ }));
    expect(await screen.findByText(/80 to 120 words/)).toBeInTheDocument();
    expect(screen.getByText("Hi {first_name},")).toBeInTheDocument();
    const editForm = screen.getByRole("form", { name: "Edit First email" });
    expect(within(editForm).queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save|Restore/ })).not.toBeInTheDocument();
  });

  it("lists the placeholders, including the company ones, under an admin's fixed text", async () => {
    const user = userEvent.setup();
    render(<StructuresScreen />);
    await user.click(await screen.findByRole("button", { name: /First email/ }));
    const form = await screen.findByRole("form", { name: "Edit First email" });
    await openSection(user, form, "greeting");

    for (const token of [
      "{first_name}",
      "{rep_name}",
      "{rep_title}",
      "{rep_title_line}",
      "{company_line}",
      "{rep_phone}",
      "{company_website}",
      "{company_linkedin}",
      "{company_location}",
      "{company_tagline}",
    ]) {
      expect(within(form).getByText(token)).toBeInTheDocument();
    }
    expect(within(form).getByText(/has no value is left out of the email/)).toBeInTheDocument();
  });

  it("shows the Company details card above the structures", async () => {
    render(<StructuresScreen />);

    expect(await screen.findByRole("heading", { name: "Company details" })).toBeInTheDocument();
    expect(await screen.findByLabelText("Website")).toHaveValue("https://alphaleo.tech/");
  });
});
