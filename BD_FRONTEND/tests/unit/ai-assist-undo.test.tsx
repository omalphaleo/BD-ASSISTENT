/**
 * Tests that "Undo AI changes" gives back the text that was there before the AI wrote (T-205).
 *
 * Needed because AI assist still writes straight into the box (the product decision of T-205 keeps
 * that), so Undo is the only safety net: it must restore the exact original text in the per-field
 * assist used by the voice, profile and structure-instruction boxes, after several runs, and after
 * the person edited the AI text. The AI call is faked; data is synthetic.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import FieldAiAssist from "@/components/content/FieldAiAssist";

const mocks = vi.hoisted(() => ({ assist: vi.fn() }));

vi.mock("@/lib/content/api", () => ({
  aiAssistSectionContentAiAssistSectionPost: mocks.assist,
}));

const ORIGINAL = "Original instruction written by an admin.";

/** One box with the per-field assist, exactly how StructureCard and the voice box use it. */
function Box() {
  const [text, setText] = useState(ORIGINAL);
  return (
    <FieldAiAssist
      section="structure_instruction"
      field={{ name: "instruction", label: "Instruction" }}
      values={{ instruction: text }}
      context={{}}
      onApply={setText}
    >
      {(_changed, action) => (
        <>
          {action}
          <textarea aria-label="Box" value={text} onChange={(event) => setText(event.target.value)} />
        </>
      )}
    </FieldAiAssist>
  );
}

function answer(text: string) {
  mocks.assist.mockResolvedValueOnce({
    data: { generated_values: { instruction: text } },
    response: { status: 200 },
  });
}

/** Opens the prompt box, types a wish and presses Generate; resolves when the box shows `shown`. */
async function generate(shown: string) {
  const open = screen.queryByLabelText("Keywords or instructions for Instruction");
  if (!open) fireEvent.click(screen.getByRole("button", { name: "AI assist for Instruction" }));
  fireEvent.change(screen.getByLabelText("Keywords or instructions for Instruction"), {
    target: { value: "make it shorter" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Generate Instruction" }));
  await waitFor(() => expect(screen.getByLabelText("Box")).toHaveValue(shown));
}

beforeEach(() => mocks.assist.mockReset());

describe("Undo AI changes (per-field assist)", () => {
  it("restores the exact original text and then the link goes away", async () => {
    answer("AI version one.");
    render(<Box />);
    await generate("AI version one.");

    fireEvent.click(screen.getByRole("button", { name: "Undo AI changes for Instruction" }));

    expect(screen.getByLabelText("Box")).toHaveValue(ORIGINAL);
    expect(screen.queryByRole("button", { name: /Undo AI changes/ })).not.toBeInTheDocument();
  });

  it("restores the text from before the AI even if the person edited the AI text", async () => {
    answer("AI version one.");
    render(<Box />);
    await generate("AI version one.");
    fireEvent.change(screen.getByLabelText("Box"), { target: { value: "AI version one, tweaked." } });

    fireEvent.click(screen.getByRole("button", { name: "Undo AI changes for Instruction" }));

    expect(screen.getByLabelText("Box")).toHaveValue(ORIGINAL);
  });

  it("after two runs, Undo goes back one step to the text before the latest run", async () => {
    answer("AI version one.");
    answer("AI version two.");
    render(<Box />);
    await generate("AI version one.");
    await generate("AI version two.");

    fireEvent.click(screen.getByRole("button", { name: "Undo AI changes for Instruction" }));

    // Undo is one step deep: it returns to what the box held just before the second run.
    expect(screen.getByLabelText("Box")).toHaveValue("AI version one.");
  });

  // KNOWN DEFECT, awaiting approval to fix: useAiAssist resets `previous` to null when a run
  // changes nothing, so Undo disappears while the first AI text is still in the box. `it.fails`
  // keeps the suite green and turns red the day the defect is fixed, so this marker gets removed.
  it.fails("a second run that changes nothing must not take away the way back to the original", async () => {
    answer("AI version one.");
    answer("AI version one."); // the AI returns the same text again
    render(<Box />);
    await generate("AI version one.");
    fireEvent.change(screen.getByLabelText("Keywords or instructions for Instruction"), {
      target: { value: "again" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate Instruction" }));
    await waitFor(() => expect(mocks.assist).toHaveBeenCalledTimes(2));

    // The first AI change is still in the box, so the person must still be able to undo it.
    fireEvent.click(screen.getByRole("button", { name: "Undo AI changes for Instruction" }));
    expect(screen.getByLabelText("Box")).toHaveValue(ORIGINAL);
  });
});
