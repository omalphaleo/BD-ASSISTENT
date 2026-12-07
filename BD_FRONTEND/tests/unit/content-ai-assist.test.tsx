/**
 * Tests for the reusable multi-field AI assist bar and its shared generation hook (M4).
 *
 * Needed so the bar opens, only the ticked "Fields to update" are sent and changed, AI-changed
 * boxes stay highlighted, errors show inline, Enter does not submit the Save form, and Undo restores
 * AI changes. The generated API function is faked; data is synthetic.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AiAssistBar, {
  aiChangedClass,
  aiTargetClass,
  useAiAssist,
} from "@/components/content/AiAssistBar";

const mocks = vi.hoisted(() => ({ assist: vi.fn() }));

vi.mock("@/lib/content/api", () => ({
  aiAssistSectionContentAiAssistSectionPost: mocks.assist,
}));

const FIELDS = [
  { name: "pain_points", label: "Typical pain points" },
  { name: "offerings", label: "Offerings to lead with" },
  { name: "avoid", label: "Things to avoid" },
] as const;

/** A card with three boxes and one bar, inside a form whose submit is watched. */
function Card({ onSubmit }: Readonly<{ onSubmit: () => void }>) {
  const [values, setValues] = useState<Record<string, string>>({
    pain_points: "old pain",
    offerings: "old offer",
    avoid: "keep me",
  });
  const ai = useAiAssist({
    section: "segment_profile",
    fields: FIELDS,
    values,
    apply: (next) => setValues((current) => ({ ...current, ...next })),
    context: { segment: "SMB" },
  });
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <AiAssistBar ai={ai} />
      {FIELDS.map((field) => (
        <label
          key={field.name}
          className={`${aiTargetClass(ai, field.name)} ${aiChangedClass(ai, field.name)}`}
        >
          {field.label}
          <textarea
            value={values[field.name]}
            onChange={(e) => setValues({ ...values, [field.name]: e.target.value })}
          />
        </label>
      ))}
    </form>
  );
}

const PLACEHOLDER = /Describe what you want to generate or update/;

/** The textarea of a box by its label . */
function box(label: string) {
  return screen.getByRole("textbox", { name: new RegExp(`^${label}`) });
}

function open() {
  fireEvent.click(screen.getByRole("button", { name: /AI assist/ }));
}

/** Ticks the given fields (the "Fields to update" chips) by label. */
function choose(...labels: string[]) {
  for (const label of labels) fireEvent.click(screen.getByRole("checkbox", { name: label }));
}

function type(text: string) {
  fireEvent.change(screen.getByPlaceholderText(PLACEHOLDER), { target: { value: text } });
}

beforeEach(() => mocks.assist.mockReset());

describe("AiAssistBar", () => {
  it("has no per-field buttons: one AI assist button, opened and closed with ×", () => {
    render(<Card onSubmit={() => {}} />);

    expect(screen.getAllByRole("button", { name: /AI assist/ })).toHaveLength(1);
    expect(screen.queryByPlaceholderText(PLACEHOLDER)).not.toBeInTheDocument();
    open();
    expect(screen.getByPlaceholderText(PLACEHOLDER)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close AI assist" }));
    expect(screen.queryByPlaceholderText(PLACEHOLDER)).not.toBeInTheDocument();
  });

  it("every field starts unticked, Generate is disabled, and the badge shows only when ticked", () => {
    const { container } = render(<Card onSubmit={() => {}} />);
    open();
    type("make it sharper please");

    expect(screen.getByText("Fields to update")).toBeInTheDocument();
    for (const field of FIELDS) {
      expect(screen.getByRole("checkbox", { name: field.label })).not.toBeChecked();
    }
    expect(screen.getByRole("button", { name: "Generate" })).toBeDisabled();
    expect(container.querySelectorAll(".field-ai-target")).toHaveLength(0);
    choose("Things to avoid");
    expect(screen.getByRole("button", { name: "Generate" })).toBeEnabled();
    expect(container.querySelectorAll(".field-ai-target")).toHaveLength(1);
  });

  it("Select all ticks every field and the link then reads Select none", () => {
    render(<Card onSubmit={() => {}} />);
    open();

    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    for (const field of FIELDS) {
      expect(screen.getByRole("checkbox", { name: field.label })).toBeChecked();
    }
    fireEvent.click(screen.getByRole("button", { name: "Select none" }));
    expect(screen.getByRole("checkbox", { name: "Typical pain points" })).not.toBeChecked();
  });

  it("unticks every field again after a successful generation", async () => {
    mocks.assist.mockResolvedValue({
      data: { generated_values: { pain_points: "new pain" } },
      response: { status: 200 },
    });
    render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points");
    type("make it sharper please");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));

    await waitFor(() => expect(box("Typical pain points")).toHaveValue("new pain"));
    expect(screen.getByRole("checkbox", { name: "Typical pain points" })).not.toBeChecked();
  });

  it("highlights only boxes whose values actually changed in the latest AI response", async () => {
    mocks.assist.mockResolvedValue({
      data: { generated_values: { pain_points: "new pain", offerings: "old offer" } },
      response: { status: 200 },
    });
    const { container } = render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points", "Offerings to lead with");
    type("make it sharper please");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));

    await waitFor(() => expect(box("Typical pain points")).toHaveValue("new pain"));
    expect(container.querySelectorAll(".field-ai-target")).toHaveLength(0);
    expect(box("Typical pain points").closest("label")).toHaveClass("field-ai-changed");
    expect(box("Offerings to lead with").closest("label")).not.toHaveClass("field-ai-changed");
  });

  it("sends and updates only the chosen fields and keeps the others as context", async () => {
    mocks.assist.mockResolvedValue({
      data: { generated_values: { pain_points: "new pain", offerings: "new offer" } },
      response: { status: 200 },
    });
    render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points", "Offerings to lead with");
    type("make it sharper please");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));

    await waitFor(() => expect(box("Typical pain points")).toHaveValue("new pain"));
    expect(box("Offerings to lead with")).toHaveValue("new offer");
    expect(box("Things to avoid")).toHaveValue("keep me");
    expect(mocks.assist.mock.calls[0][0]).toEqual({
      body: {
        section: "segment_profile",
        instruction: "make it sharper please",
        target_fields: ["pain_points", "offerings"],
        current_values: { pain_points: "old pain", offerings: "old offer" },
        context: { segment: "SMB", "Things to avoid": "keep me" },
      },
    });
  });

  it("an unclear instruction shows the server's message and leaves every box unchanged", async () => {
    const message = "I couldn't understand what you'd like to generate. Could you tell me more?";
    mocks.assist.mockResolvedValue({ error: { detail: message }, response: { status: 400 } });
    render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points");
    type("hello");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(box("Typical pain points")).toHaveValue("old pain");
    expect(screen.getByPlaceholderText(PLACEHOLDER)).toHaveValue("hello");
  });

  it("Enter generates and does not submit the surrounding Save form", async () => {
    mocks.assist.mockResolvedValue({
      data: { generated_values: { pain_points: "a", offerings: "b", avoid: "c" } },
      response: { status: 200 },
    });
    const submitted = vi.fn();
    render(<Card onSubmit={submitted} />);
    open();
    choose("Typical pain points");
    type("shorter");
    fireEvent.keyDown(screen.getByPlaceholderText(PLACEHOLDER), { key: "Enter" });

    await waitFor(() => expect(mocks.assist).toHaveBeenCalledTimes(1));
    expect(submitted).not.toHaveBeenCalled();
  });

  it("shows Generating... while it runs", async () => {
    let finish: (value: unknown) => void = () => {};
    mocks.assist.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points", "Offerings to lead with", "Things to avoid");
    type("go");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));

    expect(await screen.findByRole("button", { name: /Generating/ })).toBeDisabled();
    finish({ data: { generated_values: { pain_points: "x", offerings: "y", avoid: "z" } }, response: { status: 200 } });
    await waitFor(() => expect(box("Typical pain points")).toHaveValue("x"));
  });

  it("shows the server's message inline when AI is unavailable and leaves every box alone", async () => {
    mocks.assist.mockResolvedValue({
      error: { detail: "AI assist is unavailable right now. You can write the text yourself." },
      response: { status: 503 },
    });
    render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points", "Offerings to lead with", "Things to avoid");
    type("go");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("AI assist is unavailable");
    expect(box("Typical pain points")).toHaveValue("old pain");
    expect(screen.queryByText("Undo AI changes")).not.toBeInTheDocument();
  });

  it("one click on Undo AI changes restores every changed box, then the link goes away", async () => {
    mocks.assist.mockResolvedValue({
      data: { generated_values: { pain_points: "new pain", offerings: "new offer", avoid: "new avoid" } },
      response: { status: 200 },
    });
    render(<Card onSubmit={() => {}} />);
    open();
    choose("Typical pain points", "Offerings to lead with", "Things to avoid");
    type("go");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    fireEvent.click(await screen.findByText("Undo AI changes"));

    expect(box("Typical pain points")).toHaveValue("old pain");
    expect(box("Offerings to lead with")).toHaveValue("old offer");
    expect(box("Things to avoid")).toHaveValue("keep me");
    expect(box("Typical pain points").closest("label")).not.toHaveClass("field-ai-changed");
    expect(screen.queryByText("Undo AI changes")).not.toBeInTheDocument();
  });
});
