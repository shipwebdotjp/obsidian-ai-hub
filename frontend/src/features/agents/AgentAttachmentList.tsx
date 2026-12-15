import { FileText } from "lucide-react";
import type { AgentMessageAttachment } from "../../api/types";
import { isImageAttachment } from "./agentViewUtils";

interface AgentAttachmentListProps {
  attachments: AgentMessageAttachment[];
  tone?: "light" | "dark";
}

/** Sent/queued user-message attachments: image thumbnails and document chips. */
export function AgentAttachmentList({
  attachments,
  tone = "light",
}: AgentAttachmentListProps) {
  if (attachments.length === 0) return null;
  const documentClass =
    tone === "dark"
      ? "border-slate-700 bg-slate-800 text-slate-100"
      : "border-slate-200 bg-white text-slate-700";
  const imageClass =
    tone === "dark"
      ? "max-h-40 max-w-[12rem] rounded border border-slate-700 object-cover"
      : "max-h-40 max-w-[12rem] rounded border border-slate-200 object-cover";

  return (
    <div className="flex flex-wrap gap-1.5">
      {attachments.map((att, index) => {
        if (isImageAttachment(att)) {
          return (
            <img
              key={`${att.name}-${index}`}
              src={`data:${att.mime_type};base64,${att.data}`}
              alt={att.name}
              className={imageClass}
            />
          );
        }
        return (
          <span
            key={`${att.name}-${index}`}
            data-testid="agent-document-attachment"
            className={`inline-flex max-w-[14rem] items-center gap-1.5 rounded border px-2 py-1 text-[11px] ${documentClass}`}
            title={att.name}
          >
            <FileText className="h-3.5 w-3.5 shrink-0 opacity-80" />
            <span className="truncate">{att.name}</span>
          </span>
        );
      })}
    </div>
  );
}
