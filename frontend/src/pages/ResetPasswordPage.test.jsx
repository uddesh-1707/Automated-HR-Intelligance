import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ResetPasswordPage from "./ResetPasswordPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), logout: vi.fn(), user: null }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: mocks.user, logout: mocks.logout }) }));

function renderAt(url) {
  return render(<MemoryRouter initialEntries={[url]}><ResetPasswordPage /></MemoryRouter>);
}

function fill(password, confirm) {
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Repeat the new password"), { target: { value: confirm } });
  fireEvent.click(screen.getByRole("button", { name: /change password/i }));
}

describe("ResetPasswordPage", () => {
  beforeEach(() => { cleanup(); vi.resetAllMocks(); mocks.user = null; });

  it("shows whose link it is and changes the password only when the form is sent", async () => {
    mocks.apiRequest.mockImplementation(path => (path === "/auth/password-reset"
      ? Promise.resolve({ message: "ok" })
      : Promise.resolve({ email: "asha@example.com", expires_at: "2026-12-10T07:00:00Z" })));
    renderAt("/reset-password?token=a%2Bb");
    expect(await screen.findByText("asha@example.com")).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/auth/password-reset/check", { method: "POST", body: { token: "a+b" } });
    expect(mocks.apiRequest).toHaveBeenCalledTimes(1);  // opening the link changes nothing

    fill("a-new-password-12", "a-new-password-13");
    expect(screen.getByText("The two passwords don't match.")).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledTimes(1);

    fill("a-new-password-12", "a-new-password-12");
    await screen.findByText(/Your password has been changed/);
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/auth/password-reset", { method: "POST", body: { token: "a+b", password: "a-new-password-12" } });
    expect(screen.getByRole("link", { name: /go to sign in/i }).getAttribute("href")).toBe("/login");
    expect(mocks.logout).not.toHaveBeenCalled();  // nobody was signed in here
  });

  it("signs this browser out after the change when the reset account was signed in", async () => {
    mocks.user = { id: "u-1", role: "employee", email: "Asha@Example.com" };
    mocks.apiRequest.mockImplementation((path, options) => (path === "/auth/password-reset"
      ? Promise.resolve({ message: "ok" }) : Promise.resolve({ email: "asha@example.com", expires_at: "2026-12-10T07:00:00Z" })));
    renderAt("/reset-password?token=abc");
    await screen.findByText("asha@example.com");
    fill("a-new-password-12", "a-new-password-12");
    await screen.findByText(/Your password has been changed/);
    expect(mocks.logout).toHaveBeenCalledTimes(1);
  });

  it("keeps someone else signed in (an admin opening the employee's link)", async () => {
    mocks.user = { id: "u-admin", role: "admin", email: "admin@example.com" };
    mocks.apiRequest.mockImplementation(path => (path === "/auth/password-reset"
      ? Promise.resolve({ message: "ok" }) : Promise.resolve({ email: "asha@example.com", expires_at: "2026-12-10T07:00:00Z" })));
    renderAt("/reset-password?token=abc");
    await screen.findByText("asha@example.com");
    fill("a-new-password-12", "a-new-password-12");
    await screen.findByText(/Your password has been changed/);
    expect(mocks.logout).not.toHaveBeenCalled();  // only the reset account's sessions ended
  });

  it("explains a used or expired link, and a link without its code", async () => {
    mocks.apiRequest.mockRejectedValue(new Error("This reset link is invalid, already used or expired. Ask your administrator for a new one."));
    renderAt("/reset-password?token=old");
    expect(await screen.findByText(/already used or expired/)).toBeTruthy();
    expect(screen.queryByLabelText("New password")).toBeNull();
    cleanup();

    renderAt("/reset-password");
    expect(screen.getByText(/missing its code/)).toBeTruthy();
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledTimes(1));  // only the first page asked
  });
});
