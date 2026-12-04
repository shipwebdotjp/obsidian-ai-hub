import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LineIdentitiesTab from "./LineIdentitiesTab";
import * as peopleApi from "./peopleApi";
import { LineIdentity, LineRoom, LineRoomSender } from "./types";

vi.mock("./peopleApi");

const unresolved: LineIdentity = {
  identity_id: "lid_1",
  person_id: "peo_alice",
  person_display_name: "Alice",
  room_key: "list-name:山田家",
  room_display_name: "山田家",
  sender_name: "Alice",
  status: "unresolved",
  note: "exact-name suggestion",
  created_at: "2026-12-04T10:00:00+09:00",
  confirmed_at: null,
};

const confirmed: LineIdentity = {
  ...unresolved,
  identity_id: "lid_2",
  person_id: "peo_bob",
  person_display_name: "Bob",
  sender_name: "Robert",
  status: "confirmed",
  confirmed_at: "2026-12-04T11:00:00+09:00",
};

const ignored: LineIdentity = {
  ...unresolved,
  identity_id: "lid_3",
  person_id: "peo_carol",
  person_display_name: "Carol",
  sender_name: "Carol",
  status: "ignored",
};

const room: LineRoom = {
  room_key: "list-name:山田家",
  display_name: "山田家",
  kind: "group",
  coverage_start: "2026-09-01T00:00:00+09:00",
  coverage_end: "2026-09-30T23:59:59+09:00",
  message_count: 2,
};

const sender: LineRoomSender = {
  sender_name: "Alice",
  message_count: 2,
  first_seen_at: "2026-09-05T10:00:00+09:00",
  last_seen_at: "2026-09-06T10:00:00+09:00",
  identities: [],
};

const people = [
  {
    person_id: "peo_alice",
    display_name: "Alice",
    normalized_name: "alice",
    vault_id: null,
    aliases: [],
    summary_count: 0,
  },
];

function renderTab() {
  return render(<LineIdentitiesTab people={people} />);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(peopleApi.fetchLineIdentities).mockResolvedValue([
    unresolved,
    confirmed,
    ignored,
  ]);
  vi.mocked(peopleApi.fetchLineRooms).mockResolvedValue([room]);
  vi.mocked(peopleApi.fetchLineRoomSenders).mockResolvedValue([sender]);
});

describe("LineIdentitiesTab", () => {
  it("未確定の対応だけを初期表示し、状態ごとの件数を出す", async () => {
    renderTab();

    expect((await screen.findAllByText("Alice")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "未確定（1）" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "確定済み（1）" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "除外済み（1）" })).toBeInTheDocument();
    expect(screen.queryByText("Robert")).not.toBeInTheDocument();
    expect(screen.queryByText("Carol")).not.toBeInTheDocument();
  });

  it("候補を確定すると確定済みに切り替わる", async () => {
    const user = userEvent.setup();
    vi.mocked(peopleApi.confirmLineIdentity).mockResolvedValue({
      ...unresolved,
      status: "confirmed",
      confirmed_at: "2026-12-04T12:00:00+09:00",
    });
    renderTab();

    await screen.findAllByText("Alice");
    await user.click(screen.getByRole("button", { name: "確定" }));

    expect(peopleApi.confirmLineIdentity).toHaveBeenCalledWith("lid_1");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "未確定（0）" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "確定済み（2）" })).toBeInTheDocument();
    });
  });

  it("除外すると以後の抽出対象から外れ、未確定に戻せる", async () => {
    const user = userEvent.setup();
    vi.mocked(peopleApi.ignoreLineIdentity).mockResolvedValue({
      ...unresolved,
      status: "ignored",
    });
    vi.mocked(peopleApi.reopenLineIdentity).mockResolvedValue(unresolved);
    renderTab();

    await screen.findAllByText("Alice");
    await user.click(screen.getByRole("button", { name: "除外" }));
    expect(peopleApi.ignoreLineIdentity).toHaveBeenCalledWith("lid_1");

    await user.click(screen.getByRole("button", { name: "除外済み（2）" }));
    const row = screen.getAllByText("Alice")[0].closest("tr");
    expect(row).not.toBeNull();
    await user.click(within(row as HTMLElement).getByRole("button", { name: "未確定に戻す" }));
    expect(peopleApi.reopenLineIdentity).toHaveBeenCalledWith("lid_1");
  });

  it("ヘッダーのチェックで表示中をすべて選択・解除し、まとめて確定できる", async () => {
    const user = userEvent.setup();
    const unresolved2: LineIdentity = {
      ...unresolved,
      identity_id: "lid_4",
      person_id: "peo_dave",
      person_display_name: "Dave",
      sender_name: "Dave",
    };
    vi.mocked(peopleApi.fetchLineIdentities).mockResolvedValue([
      unresolved,
      unresolved2,
      confirmed,
      ignored,
    ]);
    vi.mocked(peopleApi.confirmLineIdentity).mockImplementation(async (identityId) => {
      const base = identityId === "lid_1" ? unresolved : unresolved2;
      return {
        ...base,
        status: "confirmed",
        confirmed_at: "2026-12-04T14:00:00+09:00",
      };
    });
    renderTab();

    await screen.findAllByText("Alice");
    const header = screen.getByRole("checkbox", {
      name: "表示中をすべて選択",
    }) as HTMLInputElement;
    await user.click(header);
    let rowCheckboxes = screen
      .getAllByRole("checkbox")
      .filter((checkbox) => checkbox !== header) as HTMLInputElement[];
    expect(rowCheckboxes).toHaveLength(2);
    expect(rowCheckboxes.every((checkbox) => checkbox.checked)).toBe(true);
    expect(
      screen.getByRole("button", { name: "チェックしたものを確定（2）" })
    ).toBeEnabled();

    await user.click(header);
    rowCheckboxes = screen
      .getAllByRole("checkbox")
      .filter((checkbox) => checkbox !== header) as HTMLInputElement[];
    expect(rowCheckboxes.every((checkbox) => !checkbox.checked)).toBe(true);
    expect(
      screen.getByRole("button", { name: "チェックしたものを確定（0）" })
    ).toBeDisabled();

    await user.click(header);
    await user.click(
      screen.getByRole("button", { name: "チェックしたものを確定（2）" })
    );
    await waitFor(() => {
      expect(peopleApi.confirmLineIdentity).toHaveBeenCalledTimes(2);
    });
    expect(peopleApi.confirmLineIdentity).toHaveBeenCalledWith("lid_1");
    expect(peopleApi.confirmLineIdentity).toHaveBeenCalledWith("lid_4");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "未確定（0）" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "確定済み（3）" })).toBeInTheDocument();
    });
  });

  it("人物・ルーム・送信者を選んで手動対応を追加できる", async () => {
    const user = userEvent.setup();
    vi.mocked(peopleApi.createLineIdentity).mockResolvedValue({
      ...unresolved,
      identity_id: "lid_new",
      status: "confirmed",
      confirmed_at: "2026-12-04T13:00:00+09:00",
    });
    renderTab();

    await screen.findAllByText("Alice");
    await user.click(screen.getByRole("button", { name: "＋ 手動対応を追加" }));
    const personInput = screen.getByLabelText("AI Hub の人物");
    await user.click(personInput);
    await user.type(personInput, "Alice");
    await user.click(await screen.findByRole("option", { name: /Alice/ }));
    await user.selectOptions(screen.getByLabelText("LINEルーム"), room.room_key);
    await waitFor(() =>
      expect(peopleApi.fetchLineRoomSenders).toHaveBeenCalledWith(room.room_key)
    );
    await user.selectOptions(
      await screen.findByLabelText("相手側の送信者名"),
      "Alice"
    );
    await user.click(screen.getByRole("button", { name: "確定済みとして登録" }));

    expect(peopleApi.createLineIdentity).toHaveBeenCalledWith({
      person_id: "peo_alice",
      room_key: room.room_key,
      sender_name: "Alice",
    });
  });
});
