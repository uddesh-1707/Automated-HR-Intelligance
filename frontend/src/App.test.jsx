import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Outlet } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const auth = vi.hoisted(() => ({ state: { user: null, loading: true } }));
vi.mock("./context/AuthContext", () => ({ useAuth: () => auth.state }));

// Layouts and pages are replaced by markers: this test is about routing only.
vi.mock("./components/AppLayout", () => ({ default: () => <Outlet /> }));
vi.mock("./components/EmployeeLayout", () => ({ default: () => <Outlet /> }));
const { page } = vi.hoisted(() => ({ page: name => ({ default: () => <h1>{name}</h1> }) }));
vi.mock("./pages/DashboardPage", () => page("Dashboard page"));
vi.mock("./pages/PayrollPage", () => page("Payroll page"));
vi.mock("./pages/TeamAccessPage", () => page("Team access page"));
vi.mock("./pages/MyProfilePage", () => page("My profile page"));
vi.mock("./pages/MyPayslipsPage", () => page("My payslips page"));

function renderAt(path) {
  const view = render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  return { finishLoading: user => { auth.state = { user, loading: false }; view.rerender(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>); } };
}

describe("App routing on reload", () => {
  afterEach(() => {
    cleanup();
    auth.state = { user: null, loading: true };
  });

  it("keeps an admin on /payroll while the saved session is checked", () => {
    const { finishLoading } = renderAt("/payroll");
    expect(screen.getByText("Loading your workspace…")).toBeInTheDocument();
    finishLoading({ email: "admin@example.com", role: "admin" });
    expect(screen.getByRole("heading", { name: "Payroll page" })).toBeInTheDocument();
  });

  it("keeps an employee on /payslips after reload", () => {
    const { finishLoading } = renderAt("/payslips");
    finishLoading({ email: "e@example.com", role: "employee" });
    expect(screen.getByRole("heading", { name: "My payslips page" })).toBeInTheDocument();
  });

  it("still sends a recruiter away from the admin-only payroll page", () => {
    const { finishLoading } = renderAt("/payroll");
    finishLoading({ email: "r@example.com", role: "recruiter" });
    expect(screen.getByRole("heading", { name: "Dashboard page" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Payroll page" })).not.toBeInTheDocument();
  });
});
