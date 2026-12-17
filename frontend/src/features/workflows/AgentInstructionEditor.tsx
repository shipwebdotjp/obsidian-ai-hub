import type { WorkflowReferenceValue } from "../../api/types";
import { isReferenceValue, type ReferenceGroup } from "./graphModel";
import ReferenceValueEditor from "./ReferenceValueEditor";

export interface AgentInstructionEditorProps {
  value: unknown;
  onChange: (value: string | WorkflowReferenceValue | undefined) => void;
  referenceGroups: ReferenceGroup[];
  testIdPrefix?: string;
}

/**
 * Optional Agent Node task instruction: a multiline literal or a typed
 * reference that resolves to a string at run time.
 */
export default function AgentInstructionEditor({
  value,
  onChange,
  referenceGroups,
  testIdPrefix = "agent-instruction",
}: AgentInstructionEditorProps) {
  const reference = isReferenceValue(value);
  return (
    <div className="space-y-1">
      <div className="flex justify-end">
        <button
          type="button"
          data-testid={`${testIdPrefix}-mode`}
          className="cursor-pointer rounded border border-slate-300 px-1 text-[10px] text-slate-600"
          onClick={() => onChange(reference ? undefined : { $ref: "" })}
        >
          {reference ? "値を入力" : "参照"}
        </button>
      </div>
      {reference ? (
        <ReferenceValueEditor
          idPrefix={`${testIdPrefix}-ref`}
          groups={referenceGroups}
          value={value}
          onChange={onChange}
        />
      ) : (
        <textarea
          data-testid={testIdPrefix}
          rows={3}
          className="w-full rounded border border-slate-300 px-1 py-0.5"
          value={typeof value === "string" ? value : ""}
          placeholder="例: 計画だけを立て、実行はしないでください"
          onChange={(event) =>
            onChange(event.target.value === "" ? undefined : event.target.value)
          }
        />
      )}
    </div>
  );
}
