import { describe, expect, it } from "vitest";
import {
  DOCUMENT_UPLOAD_ACCEPT,
  DOCUMENT_UPLOAD_MAX_BYTES,
  DOCUMENT_UPLOAD_TEXT_MAX_BYTES,
  documentUploadMaxBytes,
  isPlainTextDocumentFileName,
  isSupportedDocumentFileName,
  resolveDocumentMimeType,
} from "./documentFiles";

describe("shared document upload contract", () => {
  it("derives the accept list from the same allowlist used for validation", () => {
    expect(DOCUMENT_UPLOAD_ACCEPT.split(",")).toEqual([
      ".txt",
      ".md",
      ".markdown",
      ".pdf",
      ".docx",
    ]);
    expect(isSupportedDocumentFileName("Notes.MD")).toBe(true);
    expect(isSupportedDocumentFileName("paper.PDF")).toBe(true);
    expect(isSupportedDocumentFileName("slides.pptx")).toBe(false);
  });

  it("uses the 2MB cap only for plain-text/markdown extensions", () => {
    expect(isPlainTextDocumentFileName("memo.txt")).toBe(true);
    expect(isPlainTextDocumentFileName("notes.MARKDOWN")).toBe(true);
    expect(documentUploadMaxBytes("memo.txt")).toBe(DOCUMENT_UPLOAD_TEXT_MAX_BYTES);
    expect(documentUploadMaxBytes("doc.pdf")).toBe(DOCUMENT_UPLOAD_MAX_BYTES);
    expect(documentUploadMaxBytes("doc.docx")).toBe(DOCUMENT_UPLOAD_MAX_BYTES);
  });

  it("infers MIME from extension when the browser leaves File.type empty", () => {
    expect(resolveDocumentMimeType("notes.md", "")).toBe("text/markdown");
    expect(resolveDocumentMimeType("SCAN.PDF", "   ")).toBe("application/pdf");
    expect(resolveDocumentMimeType("memo.txt", "text/plain")).toBe("text/plain");
    expect(resolveDocumentMimeType("unknown.md", "text/x-custom")).toBe(
      "text/x-custom",
    );
    expect(resolveDocumentMimeType("unknown.bin", "")).toBe(
      "application/octet-stream",
    );
  });
});
