import { describe, expect, it } from "vitest";
import {
  contextRefKey,
  isValidContextRef,
  normalizeNotebookSourceContextRef,
  toAgentContextRef,
} from "../agentViewUtils";

describe("agent context ref mapping", () => {
  it("sends the vault id with vault file refs", () => {
    expect(
      toAgentContextRef({ kind: "vault_file", vault_id: "work", path: "a.md" }),
    ).toEqual({ kind: "vault_file", vault_id: "work", path: "a.md" });
    expect(toAgentContextRef({ kind: "vault_file", path: "a.md" })).toEqual({
      kind: "vault_file",
      vault_id: "main",
      path: "a.md",
    });
  });

  it("maps notebook source refs with representation and passage ids", () => {
    expect(
      toAgentContextRef({
        kind: "notebook_source",
        notebook_source_id: "nsrc_1",
        representation_id: "rep_1",
        passage_id: "psg_1",
      }),
    ).toEqual({
      kind: "notebook_source",
      notebook_source_id: "nsrc_1",
      representation_id: "rep_1",
      passage_id: "psg_1",
    });
  });

  it("omits unknown notebook representation and passage ids", () => {
    expect(
      toAgentContextRef({
        kind: "notebook_source",
        notebook_source_id: "nsrc_1",
      }),
    ).toEqual({ kind: "notebook_source", notebook_source_id: "nsrc_1" });
  });

  it("validates both ref kinds", () => {
    expect(isValidContextRef({ kind: "vault_file", path: "a.md" })).toBe(true);
    expect(
      isValidContextRef({
        kind: "notebook_source",
        notebook_source_id: "nsrc_1",
      }),
    ).toBe(true);
    expect(
      isValidContextRef({ kind: "notebook_source", notebook_source_id: "" }),
    ).toBe(false);
    expect(
      isValidContextRef({
        kind: "notebook_source",
        notebook_source_id: "nsrc_1",
        representation_id: 3,
      }),
    ).toBe(false);
  });

  it("normalizes only valid notebook refs", () => {
    expect(
      normalizeNotebookSourceContextRef({
        kind: "notebook_source",
        notebook_source_id: "nsrc_1",
        representation_id: "rep_1",
      }),
    ).toEqual({
      kind: "notebook_source",
      notebook_source_id: "nsrc_1",
      representation_id: "rep_1",
    });
    expect(
      normalizeNotebookSourceContextRef({ kind: "vault_file", path: "a.md" }),
    ).toBeNull();
  });

  it("keys notebook refs by source and version", () => {
    const base = {
      kind: "notebook_source" as const,
      notebook_source_id: "nsrc_1",
    };
    expect(contextRefKey(base)).toBe("notebook_source:nsrc_1::");
    expect(contextRefKey({ ...base, representation_id: "rep_1" })).not.toBe(
      contextRefKey({ ...base, representation_id: "rep_2" }),
    );
  });
});
