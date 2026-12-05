import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import NotificationBell from "./NotificationBell";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), navigate: vi.fn(), sockets: [] }));

vi.mock("../services/api", () => ({
  apiRequest: mocks.apiRequest,
  getAccessToken: () => "token-1",
  websocketUrl: path => `ws://test${path}`
}));
vi.mock("react-router-dom", async importOriginal => ({ ...(await importOriginal()), useNavigate: () => mocks.navigate }));

class FakeSocket {
  constructor(url) { this.url = url; this.sent = []; mocks.sockets.push(this); }
  send(data) { this.sent.push(JSON.parse(data)); }
  close() { this.closed = true; }
}

const leave = { id: "n-1", type: "leave_requested", title: "Asha Rao applied for leave", body: "Casual Leave, 2026-12-07", link: "/leave", created_at: new Date().toISOString(), read_at: null };

describe("NotificationBell", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.sockets.length = 0;
    vi.stubGlobal("WebSocket", FakeSocket);
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/notifications/unread-count") return Promise.resolve({ unread: 1 });
      if (path.startsWith("/notifications?")) return Promise.resolve({ items: [leave], total: 1, unread: 1, page: 1, page_size: 10 });
      if (path === "/notifications/n-1/read") return Promise.resolve({ ...leave, read_at: "2026-12-02T04:00:00Z" });
      if (path === "/notifications/read-all" && options?.method === "POST") return Promise.resolve({ updated: 1 });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows the unread count, opens a notification and marks it read", async () => {
    render(<MemoryRouter><NotificationBell /></MemoryRouter>);
    const bell = await screen.findByRole("button", { name: "Notifications, 1 unread" });
    fireEvent.click(bell);
    fireEvent.click(await screen.findByText("Asha Rao applied for leave"));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/notifications/n-1/read", { method: "POST" }));
    expect(mocks.navigate).toHaveBeenCalledWith("/leave");
    expect(screen.getByRole("button", { name: "Notifications" })).toBeInTheDocument();
  });

  it("authenticates the live connection with the first message and counts pushed notifications", async () => {
    render(<MemoryRouter><NotificationBell /></MemoryRouter>);
    await screen.findByRole("button", { name: "Notifications, 1 unread" });
    const socket = mocks.sockets[0];
    expect(socket.url).toBe("ws://test/notifications/stream");
    act(() => socket.onopen());
    expect(socket.sent).toEqual([{ type: "auth", token: "token-1" }]);
    act(() => socket.onmessage({ data: JSON.stringify({ type: "notification", notification: { ...leave, id: "n-2" } }) }));
    expect(screen.getByRole("button", { name: "Notifications, 2 unread" })).toBeInTheDocument();
  });

  it("marks everything read", async () => {
    render(<MemoryRouter><NotificationBell /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
    fireEvent.click(await screen.findByRole("button", { name: "Mark all read" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Notifications" })).toBeInTheDocument());
  });
});
