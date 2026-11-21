import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RelationsExplorerPage from "./RelationsExplorerPage";
import * as peopleApi from "./peopleApi";
import {
  PersonRelation,
  PersonRelationSummary,
  PersonRelationType,
} from "./types";

vi.mock("./peopleApi");

const parentType: PersonRelationType = {
  relation_type_id: "rlt_parent",
  slug: "parent-child",
  forward_label: "親である",
  reverse_label: "子である",
  directionality: "directed",
  description: null,
  is_builtin: true,
  is_active: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const summary: PersonRelationSummary = {
  relation_id: "rel_1",
  subject: { person_id: "p1", display_name: "Alice" },
  object: { person_id: "p2", display_name: "Bob" },
  relation_type: parentType,
  started_on: "2020-01-01",
  ended_on: null,
  note: "メモ",
  status: "active",
  evidence_count: 1,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const detail: PersonRelation = {
  relation_id: "rel_1",
  subject_person_id: "p1",
  object_person_id: "p2",
  relation_type_id: "rlt_parent",
  started_on: "2020-01-01",
  ended_on: null,
  note: "メモ",
  status: "active",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  relation_type: parentType,
  evidence: [
    {
      evidence_id: "ev_1",
      relation_id: "rel_1",
      source_type: "manual",
      source_ref: null,
      quote: "根拠の引用",
      note: null,
      observed_at: null,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
};

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/people/relations"]}>
      <RelationsExplorerPage />
    </MemoryRouter>,
  );
}

describe("RelationsExplorerPage", () => {
  beforeEach(() => {
    vi.mocked(peopleApi.fetchPeople).mockResolvedValue([
      {
        person_id: "p1",
        display_name: "Alice",
        normalized_name: "alice",
        vault_id: null,
        aliases: [],
        summary_count: 1,
      },
      {
        person_id: "p2",
        display_name: "Bob",
        normalized_name: "bob",
        vault_id: null,
        aliases: [],
        summary_count: 1,
      },
    ]);
    vi.mocked(peopleApi.fetchPersonRelationTypes).mockResolvedValue([parentType]);
    vi.mocked(peopleApi.fetchPrincipalPerson).mockResolvedValue({
      principal_person_id: "p1",
      display_name: "Alice",
    });
    vi.mocked(peopleApi.fetchPersonRelationList).mockResolvedValue({
      items: [summary],
      total: 1,
      limit: 50,
      offset: 0,
    });
    vi.mocked(peopleApi.fetchPersonRelationDetail).mockResolvedValue(detail);
  });

  it("loads the cross-person list and opens relation detail", async () => {
    const user = userEvent.setup();
    renderPage();

    const rows = await screen.findAllByTestId("relation-row");
    expect(rows).toHaveLength(1);
    expect(peopleApi.fetchPersonRelationList).toHaveBeenCalledWith(
      expect.objectContaining({ limit: 50, offset: 0 }),
    );

    await user.click(screen.getByTestId("relation-row-open"));
    expect(peopleApi.fetchPersonRelationDetail).toHaveBeenCalledWith("rel_1");
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("switches to the 1 hop tab and uses the principal as the center", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByTestId("relation-row");
    await user.click(screen.getByRole("button", { name: "1 hop" }));

    await waitFor(() => {
      expect(peopleApi.fetchPersonRelationList).toHaveBeenCalledWith(
        expect.objectContaining({ person_id: "p1", limit: 100, offset: 0 }),
      );
    });
  });

  it("applies the status filter to the list request", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByTestId("relation-row");
    await user.selectOptions(screen.getByLabelText("状態"), "active");

    await waitFor(() => {
      expect(peopleApi.fetchPersonRelationList).toHaveBeenCalledWith(
        expect.objectContaining({ status: "active", offset: 0 }),
      );
    });
  });

  it("links each person name to the 1 hop graph without opening detail", async () => {
    const user = userEvent.setup();
    renderPage();

    const row = (await screen.findAllByTestId("relation-row"))[0];
    const link = within(row).getByRole("link", { name: "Alice" });
    expect(link).toHaveAttribute(
      "href",
      "/people/relations?tab=graph&person=p1",
    );

    await user.click(link);

    await waitFor(() => {
      expect(peopleApi.fetchPersonRelationList).toHaveBeenCalledWith(
        expect.objectContaining({ person_id: "p1", limit: 100, offset: 0 }),
      );
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens relation detail from the explicit detail button", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByTestId("relation-row");
    await user.click(screen.getByTestId("relation-detail-button"));

    expect(peopleApi.fetchPersonRelationDetail).toHaveBeenCalledWith("rel_1");
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("loads the whole-relation network with the shared filters", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByTestId("relation-row");
    await user.click(screen.getByTestId("relation-tab-network"));

    await waitFor(() => {
      expect(peopleApi.fetchPersonRelationList).toHaveBeenCalledWith(
        expect.objectContaining({ limit: 100, offset: 0 }),
      );
    });
    expect(
      await screen.findByTestId("relations-network-graph"),
    ).toBeInTheDocument();
  });

  it("zooms the whole-relation canvas in and resets it", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByTestId("relation-row");
    await user.click(screen.getByTestId("relation-tab-network"));

    const reset = await screen.findByTestId("relations-network-zoom-reset");
    expect(reset).toHaveTextContent("100%");

    await user.click(screen.getByTestId("relations-network-zoom-in"));
    expect(screen.getByTestId("relations-network-zoom-reset")).toHaveTextContent(
      "125%",
    );

    await user.click(screen.getByTestId("relations-network-zoom-reset"));
    expect(screen.getByTestId("relations-network-zoom-reset")).toHaveTextContent(
      "100%",
    );

    fireEvent.keyDown(screen.getByTestId("relations-network-canvas"), {
      key: "+",
    });
    expect(screen.getByTestId("relations-network-zoom-reset")).toHaveTextContent(
      "125%",
    );
    fireEvent.keyDown(screen.getByTestId("relations-network-canvas"), {
      key: "0",
    });
    expect(screen.getByTestId("relations-network-zoom-reset")).toHaveTextContent(
      "100%",
    );
  });
});
