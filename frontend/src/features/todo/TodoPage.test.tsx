import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TodoPage from "./TodoPage";

vi.mock("../../api/client", () => {
  class ApiError extends Error {
    status: number;
    body: unknown;
    constructor(status: number, message: string, body: unknown = null) {
      super(message);
      this.status = status;
      this.body = body;
    }
  }
  return {
    ApiError,
    getTodo: vi.fn(),
    addTodoItem: vi.fn(),
    editTodoItem: vi.fn(),
    toggleTodoItem: vi.fn(),
    moveTodoItem: vi.fn(),
    deleteTodoItem: vi.fn(),
  };
});

import {
  ApiError,
  addTodoItem,
  deleteTodoItem,
  editTodoItem,
  getTodo,
  toggleTodoItem,
} from "../../api/client";

const VIEW = {
  vault_id: "main",
  path: "moc/ToDo.md",
  file_revision: "rev-1",
  sections: [
    {
      ordinal: 0,
      heading: "急ぎの件",
      kind: "open" as const,
      items: [{ id: "0:0", text: "最初のタスク", checked: false }],
    },
    {
      ordinal: 1,
      heading: "終わったこと（完了）",
      kind: "completed" as const,
      items: [{ id: "1:0", text: "前の完了", checked: true }],
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getTodo).mockResolvedValue(VIEW);
});

describe("TodoPage", () => {
  it("renders open sections and keeps completed collapsed by default", async () => {
    render(<TodoPage />);
    expect(await screen.findByText("最初のタスク")).toBeInTheDocument();
    expect(screen.queryByText("前の完了")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /終わったこと/ }));
    expect(await screen.findByText("前の完了")).toBeInTheDocument();
  });

  it("adds an item through the API", async () => {
    vi.mocked(addTodoItem).mockResolvedValue({
      ...VIEW,
      file_revision: "rev-2",
      sections: [
        VIEW.sections[0],
        VIEW.sections[1],
      ],
    });
    render(<TodoPage />);
    const input = await screen.findByLabelText("新しいタスク");
    await userEvent.type(input, "追加タスク");
    await userEvent.click(screen.getByRole("button", { name: "追加" }));

    expect(addTodoItem).toHaveBeenCalledWith({
      section_ordinal: 0,
      text: "追加タスク",
      file_revision: "rev-1",
    });
  });

  it("toggles an item as completed", async () => {
    vi.mocked(toggleTodoItem).mockResolvedValue({ ...VIEW, file_revision: "rev-2" });
    render(<TodoPage />);
    const checkbox = await screen.findByLabelText("最初のタスクを完了として切り替え");
    await userEvent.click(checkbox);

    expect(toggleTodoItem).toHaveBeenCalledWith("0:0", {
      expected_text: "最初のタスク",
      checked: true,
      file_revision: "rev-1",
    });
  });

  it("clears the editor and reloads after a 409 conflict", async () => {
    vi.mocked(editTodoItem).mockRejectedValue(new ApiError(409, "conflict"));
    vi.mocked(getTodo).mockResolvedValue(VIEW);
    render(<TodoPage />);
    await screen.findByText("最初のタスク");

    await userEvent.click(screen.getByRole("button", { name: "編集" }));
    const input = await screen.findByTestId("todo-item-edit-input");
    await userEvent.clear(input);
    await userEvent.type(input, "上書きしてはいけない");
    await userEvent.click(screen.getByRole("button", { name: "保存" }));

    expect(editTodoItem).toHaveBeenCalled();
    // Editor is closed after the conflict and the server state is reloaded.
    await vi.waitFor(() => {
      expect(screen.queryByTestId("todo-item-edit-input")).not.toBeInTheDocument();
    });
    expect(screen.getByText(/他の場所で変更されていました/)).toBeInTheDocument();
    expect(screen.getByText("最初のタスク")).toBeInTheDocument();
  });

  it("requires two-step confirmation before deleting", async () => {
    vi.mocked(deleteTodoItem).mockResolvedValue({ ...VIEW, file_revision: "rev-2" });
    render(<TodoPage />);
    await screen.findByText("最初のタスク");

    await userEvent.click(screen.getByRole("button", { name: "削除" }));
    expect(deleteTodoItem).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "本当に削除" }));
    expect(deleteTodoItem).toHaveBeenCalledWith("0:0", {
      expected_text: "最初のタスク",
      file_revision: "rev-1",
    });
  });
});
