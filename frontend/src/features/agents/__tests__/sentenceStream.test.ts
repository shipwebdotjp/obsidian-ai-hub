import { describe, expect, it } from "vitest";
import { MAX_CANDIDATE_CHARS, SentenceSplitter } from "../sentenceStream";

describe("SentenceSplitter", () => {
  it("emits at Japanese sentence terminators, keeping closing quotes", () => {
    const splitter = new SentenceSplitter();

    expect(splitter.push("こんにちは。「元気")).toEqual(["こんにちは。"]);
    expect(splitter.push("ですか？」")).toEqual(["「元気ですか？」"]);
  });

  it("keeps a sentence that is split across pushes", () => {
    const splitter = new SentenceSplitter();

    expect(splitter.push("今日は")).toEqual([]);
    expect(splitter.push("良い天気")).toEqual([]);
    expect(splitter.push("ですね。")).toEqual(["今日は良い天気ですね。"]);
  });

  it("treats newlines as boundaries", () => {
    const splitter = new SentenceSplitter();

    expect(splitter.push("見出し\n本文です。")).toEqual(["見出し", "本文です。"]);
  });

  it("emits English sentences only at a period followed by whitespace", () => {
    const splitter = new SentenceSplitter();

    expect(splitter.push("3.14 is pi. ")).toEqual(["3.14 is pi."]);
  });

  it("drops fenced code and resumes after it", () => {
    const splitter = new SentenceSplitter();

    expect(splitter.push("前です。\n```\ncode\n```\n")).toEqual(["前です。"]);
    expect(splitter.push("後です。")).toEqual(["後です。"]);
  });

  it("flushes the remaining tail", () => {
    const splitter = new SentenceSplitter();
    expect(splitter.push("終わりのない文")).toEqual([]);

    expect(splitter.flush()).toEqual(["終わりのない文"]);
    expect(splitter.flush()).toEqual([]);
  });

  it("caps a run-on candidate at the maximum length", () => {
    const splitter = new SentenceSplitter();
    const candidates = splitter.push("あ".repeat(MAX_CANDIDATE_CHARS + 10));

    expect(candidates).toHaveLength(1);
    expect(candidates[0]).toHaveLength(MAX_CANDIDATE_CHARS);
  });
});
