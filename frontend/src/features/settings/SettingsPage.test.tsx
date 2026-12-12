import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import SettingsPage from "./SettingsPage";

vi.mock("../../api/client", () => ({
  getToken: vi.fn(),
  setToken: vi.fn(),
  clearToken: vi.fn(),
  listMemories: vi.fn(),
  getNotificationSettings: vi.fn(),
  updateNotificationSettings: vi.fn(),
  getVapidPublicKey: vi.fn(),
  registerWebPushSubscription: vi.fn(),
  unregisterWebPushSubscription: vi.fn(),
  listWebPushSubscriptions: vi.fn(),
  sendNtfyTestNotification: vi.fn(),
  listPlannerCategories: vi.fn().mockResolvedValue({ categories: [] }),
  createPlannerCategory: vi.fn(),
  updatePlannerCategory: vi.fn(),
  reorderPlannerCategories: vi.fn(),
  deletePlannerCategory: vi.fn(),
  AUTH_EXPIRED_EVENT: "auth:expired",
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import {
  getToken,
  setToken,
  clearToken,
  listMemories,
  getNotificationSettings,
  updateNotificationSettings,
  listWebPushSubscriptions,
  sendNtfyTestNotification,
  ApiError,
} from "../../api/client";

const mockGetToken = vi.mocked(getToken);
const mockSetToken = vi.mocked(setToken);
const mockClearToken = vi.mocked(clearToken);
const mockListMemories = vi.mocked(listMemories);
const mockGetNotificationSettings = vi.mocked(getNotificationSettings);
const mockUpdateNotificationSettings = vi.mocked(updateNotificationSettings);
const mockListWebPushSubscriptions = vi.mocked(listWebPushSubscriptions);
const mockSendNtfyTestNotification = vi.mocked(sendNtfyTestNotification);

const baseNotificationSettings = {
  web_push_enabled: false,
  line_enabled: false,
  ntfy_enabled: false,
  web_push_action_required: false,
  web_push_failure: false,
  line_action_required: false,
  line_failure: false,
  ntfy_action_required: false,
  ntfy_failure: false,
  web_push_reminder: false,
  line_reminder: false,
  ntfy_reminder: false,
  ntfy_configured: true,
  updated_at: "2026-12-05T00:00:00Z",
};

beforeEach(() => {
  vi.clearAllMocks();
  mockGetToken.mockReturnValue("");
  mockListMemories.mockResolvedValue({ items: [], total: 0 });
  mockGetNotificationSettings.mockResolvedValue(baseNotificationSettings);
  mockListWebPushSubscriptions.mockResolvedValue([]);
  mockSendNtfyTestNotification.mockResolvedValue({ status: "sent" });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SettingsPage", () => {
  it("prefills the input with the stored token", () => {
    mockGetToken.mockReturnValue("existing-token");
    render(<SettingsPage />);
    expect(screen.getByLabelText("API token")).toHaveValue("existing-token");
  });

  it("saves and validates the token", async () => {
    render(<SettingsPage />);
    await userEvent.type(screen.getByLabelText("API token"), "new-token");
    await userEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(mockSetToken).toHaveBeenCalledWith("new-token");
    expect(mockListMemories).toHaveBeenCalledWith({ status: "candidate" });
    await waitFor(() => {
      expect(screen.getByText("トークンを保存しました")).toBeInTheDocument();
    });
  });

  it("clears the token and shows the error when validation fails", async () => {
    mockListMemories.mockRejectedValue(new ApiError(401, "Unauthorized"));
    render(<SettingsPage />);
    await userEvent.type(screen.getByLabelText("API token"), "bad-token");
    await userEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => {
      expect(mockClearToken).toHaveBeenCalled();
      expect(screen.getByText("Unauthorized")).toBeInTheDocument();
    });
  });

  it("clears the token, resets the input, and dispatches auth:expired when トークンを削除 is clicked", async () => {
    const dispatchSpy = vi
      .spyOn(window, "dispatchEvent")
      .mockImplementation(() => true);
    vi.spyOn(window, "confirm").mockImplementation(() => true);
    mockGetToken.mockReturnValue("existing-token");
    render(<SettingsPage />);
    expect(screen.getByLabelText("API token")).toHaveValue("existing-token");
    await userEvent.click(
      screen.getByRole("button", { name: "トークンを削除" }),
    );
    expect(mockClearToken).toHaveBeenCalled();
    expect(screen.getByLabelText("API token")).toHaveValue("");
    expect(dispatchSpy).toHaveBeenCalledWith(
      expect.objectContaining({ type: "auth:expired" }),
    );
  });

  it("updates the ntfy channel setting", async () => {
    mockGetToken.mockReturnValue("existing-token");
    mockUpdateNotificationSettings.mockResolvedValue({
      ...baseNotificationSettings,
      ntfy_enabled: true,
    });
    render(<SettingsPage />);
    const checkbox = await screen.findByLabelText("ntfy 有効化");
    await userEvent.click(checkbox);
    expect(mockUpdateNotificationSettings).toHaveBeenCalledWith({
      ntfy_enabled: true,
    });
  });

  it("sends an ntfy test notification", async () => {
    mockGetToken.mockReturnValue("existing-token");
    mockGetNotificationSettings.mockResolvedValue({
      ...baseNotificationSettings,
      ntfy_enabled: true,
    });
    render(<SettingsPage />);
    const button = await screen.findByRole("button", {
      name: "テスト通知を送る",
    });
    await userEvent.click(button);
    expect(mockSendNtfyTestNotification).toHaveBeenCalled();
  });
});
