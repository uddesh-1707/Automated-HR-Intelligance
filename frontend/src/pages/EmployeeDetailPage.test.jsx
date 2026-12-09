import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EmployeeDetailPage from "./EmployeeDetailPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), role: "admin" }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { email: "hr@example.com", role: mocks.role } }) }));
vi.mock("../components/Toast", () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }) }));

const employee = {
  id: "emp-1", employee_code: "EMP-0001", full_name: "Asha Rao", email: "asha@example.com", phone: "+91 99999 00000",
  department_id: null, department_name: null, designation: "Engineer", manager_id: null, manager_name: null,
  employment_type: "full_time", work_location: "Pune", date_of_joining: "2024-01-15", status: "active",
  date_of_exit: null, exit_reason: null, compensation: { annual_ctc: 1200000, currency: "INR" }, compensation_visible: true,
  direct_report_count: 0, created_at: "2024-01-15T00:00:00Z", updated_at: "2024-01-15T00:00:00Z"
};

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/employees/emp-1"]}>
      <Routes><Route path="/employees/:employeeId" element={<EmployeeDetailPage />} /></Routes>
    </MemoryRouter>
  );
}

describe("EmployeeDetailPage", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.role = "admin";
    mocks.apiRequest.mockImplementation((path, options) => {
      if (options?.method === "PATCH") return Promise.resolve({ ...employee, ...options.body });
      if (path === "/employees/emp-1") return Promise.resolve(employee);
      if (path === "/employees/emp-1/history") return Promise.resolve([]);
      if (path === "/employees/departments") return Promise.resolve([]);
      if (path.startsWith("/employees?")) return Promise.resolve({ items: [employee], total: 1, page: 1, page_size: 100 });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
  });

  it("sends only the changed fields when saving", async () => {
    renderPage();
    const designation = await screen.findByDisplayValue("Engineer");
    fireEvent.change(designation, { target: { value: "Senior Engineer" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/employees/emp-1", { method: "PATCH", body: { designation: "Senior Engineer" } }));
  });

  it("hides the salary field from recruiters", async () => {
    mocks.role = "recruiter";
    mocks.apiRequest.mockImplementation(path => {
      if (path === "/employees/emp-1") return Promise.resolve({ ...employee, compensation: null, compensation_visible: false });
      if (path.startsWith("/employees?")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 100 });
      if (path.startsWith("/documents?")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 100 });
      return Promise.resolve([]);
    });
    renderPage();
    await screen.findByDisplayValue("Engineer");
    expect(screen.queryByLabelText("Annual salary")).toBeNull();
    expect(screen.getByText("Restricted")).toBeTruthy();
  });
  it("invites an employee without an account to self-service and shows the link", async () => {
    const base = mocks.apiRequest.getMockImplementation();
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/employees/emp-1/invite" && options?.method === "POST") {
        return Promise.resolve({ id: "inv-1", email: "asha@example.com", role: "employee", status: "pending", signup_url: "http://localhost:5173/signup?invite=t&email=asha%40example.com&type=employee", emailed: false, email_error: "Email isn't set up, so copy the link and send it yourself." });
      }
      if (path === "/employees/emp-1/invite") return Promise.resolve(null);
      return base(path, options);
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Invite to self-service" }));
    expect(await screen.findByLabelText("Invitation link")).toHaveTextContent("type=employee");
    expect(mocks.apiRequest).toHaveBeenCalledWith("/employees/emp-1/invite", { method: "POST" });
  });

  it("says when the employee already has an account", async () => {
    const base = mocks.apiRequest.getMockImplementation();
    mocks.apiRequest.mockImplementation((path, options) => path === "/employees/emp-1" ? Promise.resolve({ ...employee, has_account: true }) : base(path, options));
    renderPage();
    expect(await screen.findByText("Has an account and signs in with asha@example.com.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Invite to self-service" })).not.toBeInTheDocument();
  });

  it("lets an admin create a password reset link after confirming, and shows it once", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const base = mocks.apiRequest.getMockImplementation();
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/employees/emp-1") return Promise.resolve({ ...employee, has_account: true });
      if (path === "/employees/emp-1/password-reset" && options?.method === "POST") {
        return Promise.resolve({ id: "r-1", email: "asha@example.com", status: "pending", created_at: "2026-12-09T07:00:00Z", expires_at: "2026-12-10T07:00:00Z",
          reset_url: "http://localhost:5173/reset-password?token=abc", emailed: false, email_error: "Email isn't set up, so copy the link and send it to the employee yourself." });
      }
      if (path === "/employees/emp-1/password-reset") return Promise.resolve(null);
      return base(path, options);
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Reset password" }));
    expect(await screen.findByLabelText("Reset link")).toHaveTextContent("/reset-password?token=abc");
    expect(window.confirm).toHaveBeenCalled();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/employees/emp-1/password-reset", { method: "POST" });
    expect(screen.getByText(/Link not used yet/)).toBeInTheDocument();
  });

  it("doesn't offer a password reset to recruiters", async () => {
    mocks.role = "recruiter";
    const base = mocks.apiRequest.getMockImplementation();
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/employees/emp-1") return Promise.resolve({ ...employee, has_account: true, compensation: null, compensation_visible: false });
      if (path.startsWith("/documents?")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 100 });
      return base(path, options);
    });
    renderPage();
    expect(await screen.findByText("Has an account and signs in with asha@example.com.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reset password" })).not.toBeInTheDocument();
    expect(mocks.apiRequest).not.toHaveBeenCalledWith("/employees/emp-1/password-reset");
  });
});
