import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ToastStack } from "./Toast";

describe("ToastStack", () => {
  it("dismisses an action toast after the action succeeds", async () => {
    const user = userEvent.setup();
    const action = vi.fn().mockResolvedValue(undefined);
    const onDismiss = vi.fn();
    render(
      <ToastStack
        toasts={[
          {
            id: 1,
            text: "削除しました",
            kind: "info",
            action: { label: "元に戻す", onClick: action },
          },
        ]}
        onDismiss={onDismiss}
      />,
    );

    await user.click(screen.getByRole("button", { name: "元に戻す" }));
    await waitFor(() => expect(action).toHaveBeenCalledTimes(1));
    expect(onDismiss).toHaveBeenCalledWith(1);
  });

  it("keeps the toast when the action fails", async () => {
    const user = userEvent.setup();
    const action = vi.fn().mockRejectedValue(new Error("failed"));
    const onDismiss = vi.fn();
    render(
      <ToastStack
        toasts={[
          {
            id: 2,
            text: "削除しました",
            kind: "info",
            action: { label: "元に戻す", onClick: action },
          },
        ]}
        onDismiss={onDismiss}
      />,
    );

    await user.click(screen.getByRole("button", { name: "元に戻す" }));
    await waitFor(() => expect(action).toHaveBeenCalledTimes(1));
    expect(onDismiss).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "元に戻す" })).not.toBeDisabled();
  });
});
