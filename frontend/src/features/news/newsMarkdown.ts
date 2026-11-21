import type { NewsArticle } from "../../api/types";
import { safeExternalUrl } from "../../utils/url";

/**
 * JSON の文字列リテラルは YAML のダブルクォート文字列と同じ
 * エスケープ規則（`"`、`\`、改行、制御文字）を持つ。
 */
function yamlString(value: string): string {
  return JSON.stringify(value);
}

function trimmed(value: string | null | undefined): string | null {
  const text = value?.trim();
  return text ? text : null;
}

/**
 * ニュース記事を Obsidian などに貼り付けられる Markdown ノートへ変換する。
 *
 * 先頭の frontmatter にメタ情報とタグをまとめ、本文は
 * 「タイトル（H1）→ サマリ → 本文」の順で出力する。
 * 値がない項目と、その見出しだけになるセクションは省略する。
 */
export function buildNewsMarkdown(article: NewsArticle): string {
  const title = trimmed(article.title) ?? "(無題)";
  const sourceName = trimmed(article.source_name);
  const category = trimmed(article.category);
  const url = safeExternalUrl(article.url);

  const lines: string[] = ["---", `title: ${yamlString(title)}`];
  if (sourceName) lines.push(`source: ${yamlString(sourceName)}`);
  if (article.source_id != null) lines.push(`source_id: ${article.source_id}`);
  if (url) lines.push(`url: ${yamlString(url)}`);
  if (article.published_at) {
    lines.push(`published_at: ${yamlString(article.published_at)}`);
  }
  if (article.created_at) {
    lines.push(`created_at: ${yamlString(article.created_at)}`);
  }
  if (category) lines.push(`category: ${yamlString(category)}`);
  if (article.tags.length === 0) {
    lines.push("tags: []");
  } else {
    lines.push("tags:");
    for (const tag of article.tags) {
      lines.push(`  - ${yamlString(tag)}`);
    }
  }
  lines.push(`score: ${article.score}`);
  lines.push(`id: ${yamlString(article.id)}`);
  lines.push("---", "", `# ${title}`, "");

  const summary = trimmed(article.summary);
  if (summary) {
    lines.push("## サマリ", "", summary, "");
  }
  const longSummary = trimmed(article.long_summary);
  if (longSummary) {
    lines.push("## 本文", "", longSummary, "");
  }

  return lines.join("\n").trimEnd() + "\n";
}
