function timeOfDay(value: string | null | undefined): string | null {
  if (!value) return null;
  const part = value.split("T")[1];
  if (!part || part.length < 5) return null;
  return part.slice(0, 5);
}

/** "09:00–09:15" for a segment; midnight rollover renders as "–24:00". */
export function formatActivityRange(
  start: string | null | undefined,
  end?: string | null,
): string {
  const startTime = timeOfDay(start) ?? start ?? "";
  const endTime = timeOfDay(end);
  if (!endTime) return startTime;
  if (endTime === "00:00" && startTime !== "00:00") {
    return `${startTime}–24:00`;
  }
  return `${startTime}–${endTime}`;
}
