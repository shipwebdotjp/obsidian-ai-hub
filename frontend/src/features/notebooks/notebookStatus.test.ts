import { describe, expect, it } from "vitest";
import { sourceStatusBadge } from "./notebookStatus";

describe("sourceStatusBadge", () => {
  it("treats a missing representation as reference only", () => {
    expect(sourceStatusBadge(null).status).toBe("reference");
    expect(
      sourceStatusBadge({ kind: "reference", status: "ready" }).status,
    ).toBe("reference");
  });

  it("reports excerpt availability separately from full text", () => {
    expect(
      sourceStatusBadge({ kind: "excerpt", status: "ready" }).status,
    ).toBe("excerpt");
  });

  it("maps every full-text status", () => {
    expect(
      sourceStatusBadge({ kind: "full_text", status: "pending" }).status,
    ).toBe("full_text:pending");
    expect(
      sourceStatusBadge({ kind: "full_text", status: "fetching" }).status,
    ).toBe("full_text:fetching");
    expect(
      sourceStatusBadge({ kind: "full_text", status: "ready" }).status,
    ).toBe("full_text:ready");
    expect(
      sourceStatusBadge({ kind: "full_text", status: "failed" }).status,
    ).toBe("full_text:failed");
    expect(
      sourceStatusBadge({ kind: "full_text", status: "superseded" }).status,
    ).toBe("full_text:superseded");
  });
});
