import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PeoplePage from "./PeoplePage";
import * as peopleApi from "./peopleApi";
import { Person } from "../../api/types";
import { PersonDetail, PersonRelation, PersonPropertyValue } from "./types";

vi.mock("./peopleApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./peopleApi")>();
  return {
    ...actual,
    fetchPrincipalPerson: vi.fn(),
    fetchCandidates: vi.fn(),
    fetchPeople: vi.fn(),
    fetchDuplicates: vi.fn(),
    fetchVaultReport: vi.fn(),
    fetchPersonRelationTypes: vi.fn(),
    fetchPropertyDefinitions: vi.fn(),
    fetchCandidateDetail: vi.fn(),
    promoteCandidate: vi.fn(),
    fetchPersonDetail: vi.fn(),
    fetchPersonRelations: vi.fn(),
    fetchPersonProperties: vi.fn(),
  };
});

vi.mock("./CandidateTab", () => ({
  default: (props: any) => (
    <div>
      <button
        type="button"
        onClick={() =>
          props.onSelectCandidate({
            candidate_id: "cand_1",
            display_name: "須藤義彦",
            normalized_name: "須藤義彦",
            status: "unresolved",
          })
        }
      >
        candidate-select
      </button>
      <button type="button" onClick={() => props.onPromoteCandidate()}>
        candidate-promote
      </button>
    </div>
  ),
}));

vi.mock("./PeopleListTab", () => ({
  default: (props: any) => (
    <div>
      <span data-testid="selected-person">{props.selectedPerson?.display_name ?? ""}</span>
      <span data-testid="relations">
        {(props.personRelations ?? []).map((r: any) => r.relation_id).join(",")}
      </span>
      <span data-testid="properties">
        {(props.personProperties ?? []).map((p: any) => p.value_text).join(",")}
      </span>
    </div>
  ),
}));

const oldPerson: Person = {
  person_id: "peo_old",
  display_name: "武井優子",
  normalized_name: "武井優子",
  vault_id: null,
  aliases: [],
  summary_count: 0,
};

const newPerson: Person = {
  person_id: "peo_new",
  display_name: "須藤義彦",
  normalized_name: "須藤義彦",
  vault_id: null,
  aliases: [],
  summary_count: 0,
};

function personDetail(person: Person): PersonDetail {
  return {
    ...person,
    summaries: [],
    relation_counts: { summaries: 0, aliases: 0, assignments: 0 },
  };
}

const oldRelation = { relation_id: "rel_old" } as PersonRelation;
const newRelation = { relation_id: "rel_new" } as PersonRelation;
const oldProperty = { value_text: "old-value" } as PersonPropertyValue;
const newProperty = { value_text: "new-value" } as PersonPropertyValue;

const api = vi.mocked(peopleApi);

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchPrincipalPerson.mockResolvedValue({ principal_person_id: null, display_name: null });
  api.fetchCandidates.mockResolvedValue([]);
  api.fetchPeople.mockResolvedValue([oldPerson, newPerson]);
  api.fetchDuplicates.mockResolvedValue({ vault_matches: [], same_vault_id_groups: [] });
  api.fetchVaultReport.mockResolvedValue({} as any);
  api.fetchPersonRelationTypes.mockResolvedValue([]);
  api.fetchPropertyDefinitions.mockResolvedValue([]);
  api.fetchCandidateDetail.mockResolvedValue({
    candidate_id: "cand_1",
    display_name: "須藤義彦",
    normalized_name: "須藤義彦",
    status: "unresolved",
    summaries: [],
    assigned_summaries_count: 0,
  });
  api.promoteCandidate.mockResolvedValue(personDetail(newPerson));
  api.fetchPersonDetail.mockImplementation(async (personId) =>
    personDetail(personId === oldPerson.person_id ? oldPerson : newPerson)
  );
  api.fetchPersonRelations.mockImplementation(async (personId) =>
    personId === oldPerson.person_id ? [oldRelation] : [newRelation]
  );
  api.fetchPersonProperties.mockImplementation(async (personId) =>
    personId === oldPerson.person_id ? [oldProperty] : [newProperty]
  );
});

function renderPage() {
  return render(
    <MemoryRouter initialEntries={[`/?person=${oldPerson.person_id}`]}>
      <PeoplePage />
    </MemoryRouter>
  );
}

describe("PeoplePage 候補の昇格", () => {
  it("昇格直後に新しい人物の関係・属性を表示する", async () => {
    const user = userEvent.setup();
    renderPage();

    await waitFor(() =>
      expect(screen.getByTestId("selected-person")).toHaveTextContent("武井優子")
    );
    expect(screen.getByTestId("relations")).toHaveTextContent("rel_old");
    expect(screen.getByTestId("properties")).toHaveTextContent("old-value");

    await user.click(screen.getByRole("button", { name: /未解決候補/ }));
    await user.click(screen.getByRole("button", { name: "candidate-select" }));
    await waitFor(() => expect(api.fetchCandidateDetail).toHaveBeenCalledWith("cand_1"));

    await user.click(screen.getByRole("button", { name: "candidate-promote" }));

    await waitFor(() =>
      expect(screen.getByTestId("selected-person")).toHaveTextContent("須藤義彦")
    );
    expect(api.promoteCandidate).toHaveBeenCalledWith("cand_1", "須藤義彦");
    expect(api.fetchPersonRelations).toHaveBeenLastCalledWith(newPerson.person_id);
    expect(api.fetchPersonProperties).toHaveBeenLastCalledWith(newPerson.person_id);
    expect(screen.getByTestId("relations")).toHaveTextContent("rel_new");
    expect(screen.getByTestId("properties")).toHaveTextContent("new-value");
  });
});
