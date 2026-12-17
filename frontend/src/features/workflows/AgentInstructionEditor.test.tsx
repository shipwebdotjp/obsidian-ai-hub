import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import AgentInstructionEditor from "./AgentInstructionEditor";

const groups = [
  {
    label: "実行入力",
    fields: [{ path: "run.inputs.instruction", type: "string" }],
  },
];

describe("AgentInstructionEditor", () => {
  it("edits a multiline literal instruction", () => {
    const onChange = vi.fn();
    render(
      <AgentInstructionEditor
        value=""
        onChange={onChange}
        referenceGroups={groups}
        testIdPrefix="ins"
      />,
    );
    fireEvent.change(screen.getByTestId("ins"), {
      target: { value: "line1\nline2" },
    });
    expect(onChange).toHaveBeenCalledWith("line1\nline2");
  });

  it("clears the literal to undefined", () => {
    const onChange = vi.fn();
    render(
      <AgentInstructionEditor
        value="text"
        onChange={onChange}
        referenceGroups={groups}
        testIdPrefix="ins"
      />,
    );
    fireEvent.change(screen.getByTestId("ins"), { target: { value: "" } });
    expect(onChange).toHaveBeenCalledWith(undefined);
  });

  it("switches to a typed reference and edits its path", async () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <AgentInstructionEditor
        value="text"
        onChange={onChange}
        referenceGroups={groups}
        testIdPrefix="ins"
      />,
    );
    await userEvent.click(screen.getByTestId("ins-mode"));
    expect(onChange).toHaveBeenCalledWith({ $ref: "" });

    rerender(
      <AgentInstructionEditor
        value={{ $ref: "run.inputs.instruction" }}
        onChange={onChange}
        referenceGroups={groups}
        testIdPrefix="ins"
      />,
    );
    expect(screen.getByTestId("ins-ref-ref-value")).toHaveValue(
      "run.inputs.instruction",
    );
  });
});
