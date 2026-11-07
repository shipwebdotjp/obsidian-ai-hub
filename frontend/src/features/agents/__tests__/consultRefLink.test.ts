import { describe, expect, it } from "vitest";
import { parseConsultRefParams } from "../agentViewUtils";
import { agentConsultPath } from "../../../constants/routes";

describe("parseConsultRefParams", () => {
  it("accepts a markdown path with explicit vault", () => {
    expect(parseConsultRefParams("main", "research/report.md")).toEqual({
      kind: "vault_file",
      vault_id: "main",
      path: "research/report.md",
    });
  });

  it("defaults missing vault to main", () => {
    expect(parseConsultRefParams(null, "research/report.md")).toEqual({
      kind: "vault_file",
      vault_id: "main",
      path: "research/report.md",
    });
  });

  it("rejects unsafe vault ids", () => {
    expect(parseConsultRefParams("../evil", "research/report.md")).toBeNull();
    expect(parseConsultRefParams("a/b", "research/report.md")).toBeNull();
  });

  it("rejects non-markdown, traversal, and empty paths", () => {
    expect(parseConsultRefParams("main", "research/report.txt")).toBeNull();
    expect(parseConsultRefParams("main", "../outside.md")).toBeNull();
    expect(parseConsultRefParams("main", "/research/report.md")).toBeNull();
    expect(parseConsultRefParams("main", "")).toBeNull();
    expect(parseConsultRefParams("main", "  ")).toBeNull();
    expect(parseConsultRefParams("main", null)).toBeNull();
  });

  it("trims inputs and accepts uppercase suffix", () => {
    expect(parseConsultRefParams(" main ", "  research/report.MD  ")).toEqual({
      kind: "vault_file",
      vault_id: "main",
      path: "research/report.MD",
    });
  });
});

describe("agentConsultPath", () => {
  it("encodes vault and path as query params", () => {
    const href = agentConsultPath("main", "research/a b.md");
    expect(href.startsWith("/agents?")).toBe(true);
    const query = href.split("?")[1] ?? "";
    const params = new URLSearchParams(query);
    expect(params.get("ref_vault_id")).toBe("main");
    expect(params.get("ref_path")).toBe("research/a b.md");
  });
});
