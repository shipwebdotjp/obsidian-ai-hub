export interface HitlChoiceView {
  value: string;
  label: string;
  description?: string;
}

export function normalizeHitlChoices(raw: unknown): HitlChoiceView[] {
  if (!Array.isArray(raw)) return [];
  const out: HitlChoiceView[] = [];
  for (const item of raw) {
    if (
      typeof item === "string" ||
      typeof item === "number" ||
      typeof item === "boolean"
    ) {
      out.push({ value: String(item), label: String(item) });
      continue;
    }
    if (
      item &&
      typeof item === "object" &&
      "value" in item &&
      "label" in item
    ) {
      const obj = item as {
        value: unknown;
        label: unknown;
        description?: unknown;
      };
      if (
        obj.value === null ||
        obj.value === undefined ||
        typeof obj.label !== "string"
      ) {
        continue;
      }
      out.push({
        value: String(obj.value),
        label: obj.label,
        description:
          typeof obj.description === "string" && obj.description
            ? obj.description
            : undefined,
      });
    }
  }
  return out;
}

export function parseHitlAnswer(raw: unknown): {
  value: string;
  comment: string;
} {
  if (raw === null || raw === undefined) return { value: "", comment: "" };
  if (typeof raw === "object") {
    const obj = raw as { value?: unknown; comment?: unknown };
    return {
      value:
        obj.value === null || obj.value === undefined ? "" : String(obj.value),
      comment: typeof obj.comment === "string" ? obj.comment.trim() : "",
    };
  }
  return { value: String(raw), comment: "" };
}

export function hitlChoiceLabelFor(
  choices: unknown,
  value: string,
): string {
  for (const choice of normalizeHitlChoices(choices)) {
    if (choice.value === value) return choice.label;
  }
  return value;
}

export function hitlDisplayTypeLabel(dt: string | null | undefined): string {
  if (!dt) return "";
  if (dt === "in_conversation_question") return "ASK";
  if (dt === "weekly_checkin") return "週次チェックイン";
  if (dt === "daily_interview") return "日次インタビュー";
  if (dt === "daily_person_changes") return "日次人物変更候補";
  if (dt === "line_person_changes") return "LINE人物変更候補";
  return dt;
}

const HITL_STATUS_LABELS: Record<string, string> = {
  pending_user: "回答待ち",
  ready_to_resume: "再開可能",
  running: "実行中",
  completed: "完了",
  failed: "失敗",
  cancelled: "キャンセル済み",
};

export function hitlStatusLabel(status: string): string {
  return HITL_STATUS_LABELS[status] ?? status;
}

const HITL_QUESTION_STATUS_LABELS: Record<string, string> = {
  pending: "回答待ち",
  answered: "回答済み",
  skipped: "スキップ",
  cancelled: "キャンセル",
};

export function hitlQuestionStatusLabel(status: string | null | undefined): string {
  const key = status || "pending";
  return HITL_QUESTION_STATUS_LABELS[key] ?? key;
}

export interface VoiceAnswerProvenance {
  hitl_run_id: string;
  delegation_id?: string | null;
  question_key: string;
}

export interface HitlDelegationRef {
  delegation_id?: string | null;
  hitl_run_id?: string | null;
  hitl_run_ids?: string[];
}

export function voiceAnsweredQuestionKeysFor(
  delegation: HitlDelegationRef,
  voiceAnswers: readonly VoiceAnswerProvenance[],
): string[] {
  const hitlIds = new Set<string>([
    ...(delegation.hitl_run_ids ?? []),
    ...(delegation.hitl_run_id ? [delegation.hitl_run_id] : []),
  ]);
  return voiceAnswers
    .filter((answer) => (
      (delegation.delegation_id != null && answer.delegation_id === delegation.delegation_id)
      || hitlIds.has(answer.hitl_run_id)
    ))
    .map((answer) => answer.question_key);
}
