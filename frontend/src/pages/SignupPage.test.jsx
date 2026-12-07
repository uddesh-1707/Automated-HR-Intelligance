import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SignupPage from "./SignupPage";

const mocks = vi.hoisted(() => ({
  authenticate: vi.fn(),
  navigate: vi.fn(),
  apiRequest: vi.fn()
}));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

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

  it("defaults to employee signup and emails a confirmation link", async () => {
    mocks.apiRequest.mockResolvedValue({ message: "If this work email belongs to a current employee without an account, we've sent a link to it." });
    render(
      <MemoryRouter>
        <SignupPage />
      </MemoryRouter>
    );
    expect(screen.getByRole("radio", { name: "I'm an employee" })).toHaveAttribute("aria-checked", "true");
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "asha@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByRole("button", { name: /email me a confirmation link/i }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/auth/signup/verify-email", {
      method: "POST",
      body: { email: "asha@example.com", password: "correct-horse-battery" }
    }));
    expect(await screen.findByRole("heading", { name: "Confirm your email" })).toBeInTheDocument();
    expect(mocks.authenticate).not.toHaveBeenCalled();
  });

  it("creates the employee account straight away from an HR invitation link", async () => {
    render(
      <MemoryRouter initialEntries={["/signup?invite=emp-tok&email=asha%40example.com&type=employee"]}>
        <SignupPage />
      </MemoryRouter>
    );
    expect(screen.getByRole("radio", { name: "I'm an employee" })).toHaveAttribute("aria-checked", "true");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByRole("button", { name: /create employee account/i }));
    await waitFor(() => expect(mocks.authenticate).toHaveBeenCalledWith("/auth/signup", {
      email: "asha@example.com",
      password: "correct-horse-battery",
      account_type: "employee",
      invite_token: "emp-tok"
    }));
    expect(mocks.navigate).toHaveBeenCalledWith("/");
  });

  it("asks HR signups for an invitation code and sends it", async () => {
    render(
      <MemoryRouter>
        <SignupPage />
      </MemoryRouter>
    );
    expect(screen.queryByLabelText(/invitation code/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "I'm on the HR team" }));
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "hr@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse-battery" } });
    fireEvent.change(screen.getByLabelText("Invitation code"), { target: { value: " invite-123 " } });
    fireEvent.click(screen.getByRole("button", { name: /create hr account/i }));
    await waitFor(() => expect(mocks.authenticate).toHaveBeenCalledWith("/auth/signup", {
      email: "hr@example.com",
      password: "correct-horse-battery",
      account_type: "hr",
      invite_token: "invite-123"
    }));
  });

  it("fills in HR signup from an invitation link", () => {
    render(
      <MemoryRouter initialEntries={["/signup?invite=tok-9&email=hr%40example.com"]}>
        <SignupPage />
      </MemoryRouter>
    );
    expect(screen.getByRole("radio", { name: "I'm on the HR team" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Work email")).toHaveValue("hr@example.com");
    expect(screen.getByLabelText("Invitation code")).toHaveValue("tok-9");
  });
});
