import { describe, expect, it } from "vitest";
import {
  buildNotebookSourceIndex,
  describeContextRef,
  isSelectableNotebookSource,
  notebookSourceTitle,
  toNotebookSourceRef,
} from "./notebookSourceRefs";
import type { NotebookSourceItem } from "./types";

function source(
  overrides: Partial<NotebookSourceItem> & {
    notebook_source_id: string;
    title?: string | null;
  },
): NotebookSourceItem {
  const { notebook_source_id, title, ...rest } = overrides;
  return {
    notebook_source_id,
    source: {
      source_id: `src_${notebook_source_id}`,
      provider_kind: "vectorsearch",
      canonical_key: `doc-${notebook_source_id}`,
      normalized_url: null,
      title: title === undefined ? `資料 ${notebook_source_id}` : title,
      language: "ja",
    },
    representation: { kind: "excerpt", status: "ready" },
    context_policy: "manual",
    added_at: "2026-01-01T00:00:00Z",
    ...rest,
  };
}

describe("notebook source refs", () => {
  it("matches answer refs to sources by notebook_source_id", () => {
    const index = buildNotebookSourceIndex([
      source({ notebook_source_id: "nsrc_1", title: "講演の抜粋" }),
    ]);
    expect(
      describeContextRef(
        { kind: "notebook_source", notebook_source_id: "nsrc_1" },
        index,
      ),
    ).toMatchObject({
      kind: "notebook_source",
      label: "講演の抜粋",
      missing: false,
    });
  });

  it("marks refs whose source is no longer in the notebook", () => {
    const index = buildNotebookSourceIndex([]);
    expect(
      describeContextRef(
        { kind: "notebook_source", notebook_source_id: "nsrc_gone" },
        index,
      ).missing,
    ).toBe(true);
  });

  it("does not mark refs missing while sources are still loading", () => {
    expect(
      describeContextRef(
        { kind: "notebook_source", notebook_source_id: "nsrc_1" },
        buildNotebookSourceIndex(undefined),
      ).missing,
    ).toBe(false);
  });

  it("describes vault refs with their vault id", () => {
    expect(
      describeContextRef(
        { kind: "vault_file", vault_id: "work", path: "下書き/筋書き.md" },
        new Map(),
      ),
    ).toEqual({
      key: "work:下書き/筋書き.md",
      kind: "vault_file",
      label: "下書き/筋書き.md",
      detail: "work",
      missing: false,
    });
  });

  it("only selects ready excerpt or full text sources", () => {
    expect(isSelectableNotebookSource(source({ notebook_source_id: "a" }))).toBe(
      true,
    );
    expect(
      isSelectableNotebookSource(
        source({
          notebook_source_id: "b",
          representation: { kind: "reference", status: "ready" },
        }),
      ),
    ).toBe(false);
    expect(
      isSelectableNotebookSource(
        source({
          notebook_source_id: "c",
          representation: { kind: "full_text", status: "fetching" },
        }),
      ),
    ).toBe(false);
    expect(
      isSelectableNotebookSource(
        source({ notebook_source_id: "d", representation: null }),
      ),
    ).toBe(false);
  });

  it("passes representation_id only when the detail exposes it", () => {
    expect(
      toNotebookSourceRef(
        source({
          notebook_source_id: "nsrc_1",
          representation: {
            representation_id: "rep_1",
            kind: "excerpt",
            status: "ready",
          },
        }),
      ),
    ).toEqual({
      kind: "notebook_source",
      notebook_source_id: "nsrc_1",
      representation_id: "rep_1",
    });
    expect(toNotebookSourceRef(source({ notebook_source_id: "nsrc_2" }))).toEqual(
      { kind: "notebook_source", notebook_source_id: "nsrc_2" },
    );
  });

  it("falls back to url then canonical key for titles", () => {
    const item = source({ notebook_source_id: "nsrc_1", title: null });
    expect(notebookSourceTitle(item)).toBe("doc-nsrc_1");
  });
});
