import { describe, expect, it } from "vitest";
import { formatDateTime } from "./date";

describe("formatDateTime", () => {
  it("formats a date with the year by default", () => {
    expect(formatDateTime("2026-11-12T09:05:00")).toBe("2026/11/12(木) 09:05");
  });

  it("omits the year when requested", () => {
    expect(formatDateTime("2026-11-12T09:05:00", { omitYear: true })).toBe(
      "11/12(木) 09:05",
    );
  });

  it("returns an empty string for invalid input", () => {
    expect(formatDateTime("")).toBe("");
    expect(formatDateTime("not-a-date")).toBe("");
  });
});
