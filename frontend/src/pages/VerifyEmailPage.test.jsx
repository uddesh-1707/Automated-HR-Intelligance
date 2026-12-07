import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import VerifyEmailPage from "./VerifyEmailPage";

const mocks = vi.hoisted(() => ({ authenticate: vi.fn(), navigate: vi.fn() }));

vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ authenticate: mocks.authenticate }) }));
vi.mock("react-router-dom", async importOriginal => {
  const actual = await importOriginal();
  return { ...actual, useNavigate: () => mocks.navigate };
});

describe("VerifyEmailPage", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("creates the account only when the button is pressed", async () => {
    mocks.authenticate.mockResolvedValue(undefined);
    render(<MemoryRouter initialEntries={["/verify-email?token=abc"]}><VerifyEmailPage /></MemoryRouter>);
    expect(mocks.authenticate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /confirm and create account/i }));
    await waitFor(() => expect(mocks.authenticate).toHaveBeenCalledWith("/auth/signup/verify-email/confirm", { token: "abc" }));
    expect(mocks.navigate).toHaveBeenCalledWith("/");
  });

  it("shows why an expired link failed", async () => {
    mocks.authenticate.mockRejectedValue(new Error("This link is invalid or has expired. Sign up again to get a new one."));
    render(<MemoryRouter initialEntries={["/verify-email?token=old"]}><VerifyEmailPage /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: /confirm and create account/i }));
    expect(await screen.findByText(/invalid or has expired/)).toBeInTheDocument();
    expect(mocks.navigate).not.toHaveBeenCalled();
  });

  it("explains a link with no code", () => {
    render(<MemoryRouter initialEntries={["/verify-email"]}><VerifyEmailPage /></MemoryRouter>);
    expect(screen.getByText(/missing its code/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
