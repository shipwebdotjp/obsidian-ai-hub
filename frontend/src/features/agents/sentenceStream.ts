/**
 * Turn the streamed assistant text into sentence-sized candidates.
 *
 * The server is the authority for normalization, segmentation and cache keys;
 * this splitter only decides *when* a candidate is stable enough to send.
 * Code fences are held until they close and then dropped (the server would
 * replace them with an omission notice, which is not worth speaking
 * repeatedly during a streaming reply).
 */

export const MAX_CANDIDATE_CHARS = 300;

const CLOSING_CHARS = new Set(["」", "』", "）", "】", "”", "’", '"', "'"]);

export class SentenceSplitter {
  private buffer = "";
  private inFence = false;

  reset(): void {
    this.buffer = "";
    this.inFence = false;
  }

  push(delta: string): string[] {
    if (!delta) return [];
    this.buffer += delta;
    return this.drain(false);
  }

  /** Return the remaining text (if any) as the final candidate(s). */
  flush(): string[] {
    const candidates = this.drain(true);
    let rest = this.buffer.trim();
    this.buffer = "";
    if (!rest) return candidates;
    const out: string[] = [];
    while (rest.length > MAX_CANDIDATE_CHARS) {
      this.consume(rest.slice(0, MAX_CANDIDATE_CHARS), out);
      rest = rest.slice(MAX_CANDIDATE_CHARS).trim();
    }
    this.consume(rest, out);
    return [...candidates, ...out];
  }

  private drain(final: boolean): string[] {
    const out: string[] = [];
    for (;;) {
      const cut = this.findBoundary(final);
      if (cut < 0) break;
      const candidate = this.buffer.slice(0, cut).trim();
      this.buffer = this.buffer.slice(cut);
      this.consume(candidate, out);
    }
    return out;
  }

  private findBoundary(final: boolean): number {
    for (let i = 0; i < this.buffer.length; i += 1) {
      const char = this.buffer[i];
      const isTerminator =
        char === "。" ||
        char === "！" ||
        char === "？" ||
        char === "!" ||
        char === "?" ||
        (char === "." &&
          (i + 1 >= this.buffer.length ||
            /\s/.test(this.buffer[i + 1] ?? "")));
      if (isTerminator) {
        let end = i + 1;
        while (end < this.buffer.length && CLOSING_CHARS.has(this.buffer[end])) {
          end += 1;
        }
        return end;
      }
      if (char === "\n") return i + 1;
    }
    if (!final && this.buffer.length >= MAX_CANDIDATE_CHARS) {
      return MAX_CANDIDATE_CHARS;
    }
    return -1;
  }

  private consume(candidate: string, out: string[]): void {
    if (!candidate) return;
    const fences = candidate.match(/```/g)?.length ?? 0;
    if (fences > 0) {
      const wasInFence = this.inFence;
      if (fences % 2 === 1) this.inFence = !this.inFence;
      // Keep speakable text around an inline fence; drop the fenced span.
      if (!wasInFence) {
        const before = candidate.slice(0, candidate.indexOf("```")).trim();
        if (before) out.push(before);
      }
      if (!this.inFence) {
        const last = candidate.lastIndexOf("```");
        const after = candidate.slice(last + 3).trim();
        if (after) out.push(after);
      }
      return;
    }
    if (this.inFence) return;
    out.push(candidate);
  }
}
