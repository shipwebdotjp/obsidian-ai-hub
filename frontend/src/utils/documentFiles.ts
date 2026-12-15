/**
 * Upload contract shared by Notebook file uploads and Agent chat attachments.
 * Keep in sync with obsidian_ai_hub.documents.extraction limits/allowed formats.
 */
export const DOCUMENT_UPLOAD_MAX_BYTES = 20 * 1024 * 1024;
export const DOCUMENT_UPLOAD_TEXT_MAX_BYTES = 2 * 1024 * 1024;

const SUPPORTED_DOCUMENT_EXTENSIONS = [".txt", ".md", ".markdown", ".pdf", ".docx"];
const PLAIN_TEXT_DOCUMENT_EXTENSIONS = [".txt", ".md", ".markdown"];
export const DOCUMENT_UPLOAD_ACCEPT = SUPPORTED_DOCUMENT_EXTENSIONS.join(",");
const DOCUMENT_MIME_BY_EXTENSION: Record<string, string> = {
  ".txt": "text/plain",
  ".md": "text/markdown",
  ".markdown": "text/markdown",
  ".pdf": "application/pdf",
  ".docx":
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
};

function matchesExtension(name: string, extensions: readonly string[]): boolean {
  const lower = name.toLowerCase();
  return extensions.some((extension) => lower.endsWith(extension));
}

export function isSupportedDocumentFileName(name: string): boolean {
  return matchesExtension(name, SUPPORTED_DOCUMENT_EXTENSIONS);
}

export function isPlainTextDocumentFileName(name: string): boolean {
  return matchesExtension(name, PLAIN_TEXT_DOCUMENT_EXTENSIONS);
}

/** Browsers sometimes leave File.type empty (notably Markdown); infer from extension. */
export function resolveDocumentMimeType(name: string, declaredType?: string): string {
  const declared = (declaredType ?? "").trim();
  if (declared) return declared;
  const lower = name.toLowerCase();
  const match = Object.keys(DOCUMENT_MIME_BY_EXTENSION).find((extension) =>
    lower.endsWith(extension),
  );
  return match ? DOCUMENT_MIME_BY_EXTENSION[match] : "application/octet-stream";
}

export function documentUploadMaxBytes(name: string): number {
  return isPlainTextDocumentFileName(name)
    ? DOCUMENT_UPLOAD_TEXT_MAX_BYTES
    : DOCUMENT_UPLOAD_MAX_BYTES;
}
