import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SignupPage from "./SignupPage";

const mocks = vi.hoisted(() => ({
  authenticate: vi.fn(),
  navigate: vi.fn()
}));

vi.mock("../context/AuthContext", () => ({
  useAuth: () => ({ authenticate: mocks.authenticate })
}));

vi.mock("react-router-dom", async importOriginal => {
  const actual = await importOriginal();
  return { ...actual, useNavigate: () => mocks.navigate };
});

describe("SignupPage", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.authenticate.mockResolvedValue(undefined);
  });

  it("defaults to employee signup and sends the account type", async () => {
    render(
      <MemoryRouter>
        <SignupPage />
      </MemoryRouter>
    );
    expect(screen.getByRole("radio", { name: "I'm an employee" })).toHaveAttribute("aria-checked", "true");
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "asha@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByRole("button", { name: /create employee account/i }));
    await waitFor(() => expect(mocks.authenticate).toHaveBeenCalledWith("/auth/signup", {
      email: "asha@example.com",
      password: "correct-horse-battery",
      account_type: "employee"
    }));
  });

  it("submits HR (recruiter) signup when HR is chosen", async () => {
    render(
      <MemoryRouter>
        <SignupPage />
      </MemoryRouter>
    );
    expect(screen.getByLabelText("Work email")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    expect(screen.queryByLabelText(/invite/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "I'm on the HR team" }));
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "hr@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByRole("button", { name: /create hr account/i }));
    await waitFor(() => expect(mocks.authenticate).toHaveBeenCalledWith("/auth/signup", {
      email: "hr@example.com",
      password: "correct-horse-battery",
      account_type: "hr"
    }));
  });
});
