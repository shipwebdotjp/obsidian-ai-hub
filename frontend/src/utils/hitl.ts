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
