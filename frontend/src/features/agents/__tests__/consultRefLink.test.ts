import { describe, expect, it } from "vitest";
import { MAX_AGENT_CONTEXT_REFS, parseAgentHandoffRefsParam } from "../agentViewUtils";
import {
  AGENT_HANDOFF_REFS_PARAM,
  agentHandoffPath,
  agentNewChatHandoffPath,
} from "../../../constants/routes";

function refsParam(refs: unknown): string {
  return JSON.stringify(refs);
}

describe("parseAgentHandoffRefsParam", () => {
  it("accepts an array of refs with explicit vaults", () => {
    expect(
      parseAgentHandoffRefsParam(
        refsParam([
          { vault_id: "main", path: "research/report.md" },
          { vault_id: "ai", path: "notes/a.md" },
        ]),
      ),
    ).toEqual([
      { kind: "vault_file", vault_id: "main", path: "research/report.md" },
      { kind: "vault_file", vault_id: "ai", path: "notes/a.md" },
    ]);
  });

  it("defaults missing vaults to main", () => {
    expect(parseAgentHandoffRefsParam(refsParam([{ path: "research/report.md" }]))).toEqual([
      { kind: "vault_file", vault_id: "main", path: "research/report.md" },
    ]);
    expect(
      parseAgentHandoffRefsParam(refsParam([{ vault_id: "", path: "research/report.md" }])),
    ).toEqual([
      { kind: "vault_file", vault_id: "main", path: "research/report.md" },
    ]);
  });

  it("trims inputs and accepts an uppercase suffix", () => {
    expect(
      parseAgentHandoffRefsParam(
        refsParam([{ vault_id: " main ", path: "  research/report.MD  " }]),
      ),
    ).toEqual([
      { kind: "vault_file", vault_id: "main", path: "research/report.MD" },
    ]);
  });

  it("accepts a filename containing two dots", () => {
    expect(parseAgentHandoffRefsParam(refsParam([{ path: "a..b.md" }]))).toEqual([
      { kind: "vault_file", vault_id: "main", path: "a..b.md" },
    ]);
  });

  it("rejects a non-array or an empty array", () => {
    expect(parseAgentHandoffRefsParam(null)).toBeNull();
    expect(parseAgentHandoffRefsParam("")).toBeNull();
    expect(parseAgentHandoffRefsParam("not json")).toBeNull();
    expect(parseAgentHandoffRefsParam("{}")).toBeNull();
    expect(parseAgentHandoffRefsParam("[]")).toBeNull();
  });

  it("rejects more refs than the per-message limit", () => {
    const tooMany = Array.from({ length: MAX_AGENT_CONTEXT_REFS + 1 }, (_, index) => ({
      path: `research/${index}.md`,
    }));
    expect(parseAgentHandoffRefsParam(refsParam(tooMany))).toBeNull();
  });

  it("rejects unsafe vault ids", () => {
    for (const vaultId of ["../evil", "a/b", "a\\b", "a\u0000b", ".."]) {
      expect(
        parseAgentHandoffRefsParam(refsParam([{ vault_id: vaultId, path: "research/report.md" }])),
      ).toBeNull();
    }
  });

  it("rejects non-markdown, traversal, absolute, and empty paths", () => {
    for (const path of [
      "research/report.txt",
      "../outside.md",
      "research/../../outside.md",
      "/research/report.md",
      "",
      "   ",
    ]) {
      expect(parseAgentHandoffRefsParam(refsParam([{ path }]))).toBeNull();
    }
    expect(parseAgentHandoffRefsParam(refsParam([{ path: 123 }]))).toBeNull();
  });

  it("rejects backslashes, drive letters, control characters, and overlong paths", () => {
    for (const path of [
      "research\\report.md",
      "C:report.md",
      "research/report\u0001.md",
      `${"a".repeat(1025)}.md`,
    ]) {
      expect(parseAgentHandoffRefsParam(refsParam([{ path }]))).toBeNull();
    }
  });

  it("rejects duplicate refs", () => {
    expect(
      parseAgentHandoffRefsParam(
        refsParam([
          { vault_id: "main", path: "research/report.md" },
          { path: "research/report.md" },
        ]),
      ),
    ).toBeNull();
  });
});

describe("agentHandoffPath", () => {
  it("encodes the refs array in the handoff URL", () => {
    const href = agentHandoffPath([
      { vault_id: "main", path: "research/a b.md" },
      { path: "notes/c.md" },
    ]);
    expect(href.startsWith("/agents/handoff?")).toBe(true);

    const params = new URLSearchParams(href.split("?")[1] ?? "");
    expect(JSON.parse(params.get(AGENT_HANDOFF_REFS_PARAM) ?? "[]")).toEqual([
      { vault_id: "main", path: "research/a b.md" },
      { vault_id: "main", path: "notes/c.md" },
    ]);
  });
});

describe("agentNewChatHandoffPath", () => {
  it("encodes the refs array in the new-chat URL", () => {
    const href = agentNewChatHandoffPath("agent_1", [
      { vault_id: "ai", path: "notes/a.md" },
    ]);
    expect(href.startsWith("/agents/new/agent_1?")).toBe(true);

    const params = new URLSearchParams(href.split("?")[1] ?? "");
    expect(JSON.parse(params.get(AGENT_HANDOFF_REFS_PARAM) ?? "[]")).toEqual([
      { vault_id: "ai", path: "notes/a.md" },
    ]);
  });

  it("carries a prompt when provided", () => {
    const href = agentNewChatHandoffPath(
      "agent_1",
      [{ vault_id: "main", path: "notes/a.md" }],
      "要約して",
    );
    const params = new URLSearchParams(href.split("?")[1] ?? "");
    expect(params.get("prompt")).toBe("要約して");
  });
});
