import { describe, expect, it } from "vitest";

import type { NewsArticle } from "../../api/types";
import { buildNewsMarkdown } from "./newsMarkdown";

function makeArticle(overrides: Partial<NewsArticle> = {}): NewsArticle {
  return {
    id: "a1",
    source_id: 1,
    source_name: "Source One",
    title: "Article One",
    summary: "Short summary one",
    long_summary: "Long summary one",
    category: "ai",
    tags: ["agent", "llm"],
    score: 80,
    url: "https://example.com/a1",
    published_at: "2026-11-09T12:00:00+00:00",
    created_at: "2026-11-09T00:00:00+00:00",
    mark: null,
    ...overrides,
  };
}

describe("buildNewsMarkdown", () => {
  it("writes metadata and tags into frontmatter", () => {
    const markdown = buildNewsMarkdown(makeArticle());

    expect(markdown.startsWith("---\n")).toBe(true);
    expect(markdown).toContain('title: "Article One"');
    expect(markdown).toContain('source: "Source One"');
    expect(markdown).toContain("source_id: 1");
    expect(markdown).toContain('url: "https://example.com/a1"');
    expect(markdown).toContain('published_at: "2026-11-09T12:00:00+00:00"');
    expect(markdown).toContain('created_at: "2026-11-09T00:00:00+00:00"');
    expect(markdown).toContain('category: "ai"');
    expect(markdown).toContain("tags:\n  - \"agent\"\n  - \"llm\"");
    expect(markdown).toContain("score: 80");
    expect(markdown).toContain('id: "a1"');
    expect(markdown).toContain("\n---\n");
  });

  it("writes the title, summary, and long summary in order", () => {
    const markdown = buildNewsMarkdown(makeArticle());
    const body = markdown.split("\n---\n")[1] ?? "";

    expect(body.indexOf("# Article One")).toBeGreaterThanOrEqual(0);
    expect(body.indexOf("## サマリ")).toBeGreaterThan(
      body.indexOf("# Article One"),
    );
    expect(body.indexOf("Short summary one")).toBeGreaterThan(
      body.indexOf("## サマリ"),
    );
    expect(body.indexOf("## 本文")).toBeGreaterThan(
      body.indexOf("Short summary one"),
    );
    expect(body.indexOf("Long summary one")).toBeGreaterThan(
      body.indexOf("## 本文"),
    );
  });

  it("omits sections and metadata when the article has no value", () => {
    const markdown = buildNewsMarkdown(
      makeArticle({
        source_id: null,
        source_name: null,
        summary: null,
        long_summary: null,
        category: null,
        tags: [],
        url: null,
      }),
    );

    expect(markdown).toContain("tags: []");
    expect(markdown).not.toContain("source:");
    expect(markdown).not.toContain("source_id:");
    expect(markdown).not.toContain("url:");
    expect(markdown).not.toContain("category:");
    expect(markdown).not.toContain("## サマリ");
    expect(markdown).not.toContain("## 本文");
    expect(markdown).toContain("# Article One");
  });

  it("omits non-http(s) urls and escapes frontmatter values", () => {
    const markdown = buildNewsMarkdown(
      makeArticle({
        title: 'Title "quoted"\nwith newline',
        tags: ['tag "one"', "back\\slash"],
        url: "javascript:alert(1)",
      }),
    );

    expect(markdown).not.toContain("url:");
    expect(markdown).toContain('title: "Title \\"quoted\\"\\nwith newline"');
    expect(markdown).toContain('  - "tag \\"one\\""');
    expect(markdown).toContain('  - "back\\\\slash"');
  });
});
