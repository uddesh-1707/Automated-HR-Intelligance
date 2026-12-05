import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TeamAccessPage from "./TeamAccessPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));

const pending = { id: "i-1", email: "old@example.com", role: "recruiter", status: "pending", created_at: "2026-12-01T04:00:00Z", expires_at: "2026-12-08T04:00:00Z" };

describe("TeamAccessPage", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("creates an invitation, shows its link once and can revoke a pending one", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/auth/invites" && options?.method === "POST") {
        return Promise.resolve({ ...pending, id: "i-2", email: options.body.email, token: "t", signup_url: "http://localhost:5173/signup?invite=t" });
      }
      if (path === "/auth/invites") return Promise.resolve([pending]);
      if (path === "/auth/invites/i-1/revoke") return Promise.resolve({ ...pending, status: "revoked" });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter><TeamAccessPage /></MemoryRouter>);
    expect(await screen.findByText("old@example.com")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Work email to invite"), { target: { value: "new@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByLabelText("Invitation link")).toHaveTextContent("http://localhost:5173/signup?invite=t");
    expect(mocks.apiRequest).toHaveBeenCalledWith("/auth/invites", { method: "POST", body: { email: "new@example.com" } });

    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/auth/invites/i-1/revoke", { method: "POST" }));
  });
});
