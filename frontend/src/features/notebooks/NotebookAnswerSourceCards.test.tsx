import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import NotebookAnswerSourceCards from "./NotebookAnswerSourceCards";
import type { NotebookAnswerSource } from "./types";

const SOURCES: NotebookAnswerSource[] = [
  {
    passage_id: "psg1",
    source_id: "src1",
    notebook_source_id: "nbs1",
    title: "祈りを学ぶ",
    position_label: "15節",
    excerpt: "祈りは神との親しい関係を保つ助けになります。",
  },
];

describe("NotebookAnswerSourceCards", () => {
  it("renders one card per structured source", () => {
    render(<NotebookAnswerSourceCards sources={SOURCES} />);
    const cards = screen.getAllByTestId("notebook-answer-source-card");
    expect(cards).toHaveLength(1);
    expect(cards[0]).toHaveAttribute("data-passage-id", "psg1");
    expect(cards[0]).toHaveAttribute("data-source-id", "src1");
    expect(cards[0]).toHaveTextContent("祈りを学ぶ");
    expect(cards[0]).toHaveTextContent("15節");
  });

  it("renders nothing without sources", () => {
    const { container } = render(<NotebookAnswerSourceCards sources={[]} />);
    expect(container).toBeEmptyDOMElement();
    const empty = render(<NotebookAnswerSourceCards sources={null} />);
    expect(empty.container).toBeEmptyDOMElement();
  });

  it("falls back to the passage id when no title is present", () => {
    render(<NotebookAnswerSourceCards sources={[{ passage_id: "psg2" }]} />);
    expect(screen.getByTestId("notebook-answer-source-card")).toHaveTextContent(
      "psg2",
    );
  });
});
