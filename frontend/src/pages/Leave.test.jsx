import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import MyLeavePage from "./MyLeavePage";
import LeavePage from "./LeavePage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { email: "hr@example.com", role: "admin" } }) }));

const casual = { id: "t-cl", code: "CL", name: "Casual Leave", annual_quota: 12, paid: true, allow_half_day: true, counts_all_days: false, active: true };
const balance = { leave_type: casual, year: 2026, entitled: 12, adjustments: 0, used: 2, pending: 0, available: 10 };
const request = {
  id: "r-1", employee: { id: "e-1", employee_code: "EMP-0002", full_name: "Ravi Kumar" }, leave_type: casual,
  start_date: "2026-12-07", end_date: "2026-12-08", half_day: null, days: 2, reason: "Wedding", status: "pending",
  applied_at: "2026-12-02T04:00:00Z", can_cancel: true, can_decide: true
};

describe("Leave pages", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-02T04:00:00Z"));
  });

  it("shows balances, quotes working days and applies for leave", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/me/leave/types") return Promise.resolve([casual]);
      if (path.startsWith("/me/leave/balances")) return Promise.resolve([balance]);
      if (path.startsWith("/me/leave/requests") && options?.method === "POST") return Promise.resolve({ ...request, employee: { ...request.employee, full_name: "Asha" } });
      if (path.startsWith("/me/leave/requests")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 100, counts: {} });
      if (path === "/me/profile") return Promise.resolve({ direct_report_count: 0 });
      if (path.startsWith("/me/leave/quote")) return Promise.resolve({ days: 2, skipped: ["05 Dec (Sat): weekly off"] });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter><MyLeavePage /></MemoryRouter>);
    expect(await screen.findByText("Casual Leave")).toBeInTheDocument();
    expect(screen.getByText("10")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Leave type"), { target: { value: "t-cl" } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-04" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-12-07" } });
    expect(await screen.findByText(/05 Dec \(Sat\): weekly off/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Wedding" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/me/leave/requests", {
      method: "POST",
      body: { leave_type_id: "t-cl", start_date: "2026-12-04", end_date: "2026-12-07", half_day: null, reason: "Wedding" }
    }));
  });

  it("lets an administrator approve a pending request", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path.startsWith("/leave/requests?")) return Promise.resolve({ items: [request], total: 1, page: 1, page_size: 25, counts: { pending: 1, approved: 0, rejected: 0, cancelled: 0 } });
      if (options?.method === "POST") return Promise.resolve({ ...request, status: "approved" });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter initialEntries={["/leave"]}><LeavePage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/leave/requests/r-1/decision", { method: "POST", body: { decision: "approve", note: null } }));
    expect(mocks.toast.success).toHaveBeenCalledWith("Ravi Kumar's CL approved.");
  });

  it("shows who a request waits for, and an HR override needs a reason", async () => {
    const waiting = {
      ...request, can_decide: true, decide_as: "override", waiting_for: "Meera Iyer (reporting manager)",
      approval: [{ kind: "manager", label: "Reporting manager", approver_name: "Meera Iyer", status: "pending", override: false }]
    };
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path.startsWith("/leave/requests?")) return Promise.resolve({ items: [waiting], total: 1, page: 1, page_size: 25, counts: { pending: 1, approved: 0, rejected: 0, cancelled: 0 } });
      if (options?.method === "POST") return Promise.resolve({ ...waiting, status: "approved", overridden: true });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter initialEntries={["/leave"]}><LeavePage /></MemoryRouter>);
    expect(await screen.findByText("Waiting for Meera Iyer (reporting manager)")).toBeInTheDocument();
    expect(screen.getByText(/Deciding now is an HR override/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Override: approve" }));
    expect(mocks.toast.error).toHaveBeenCalledWith("Give a reason for overriding: it is waiting for Meera Iyer (reporting manager).");
    expect(mocks.apiRequest).not.toHaveBeenCalledWith("/leave/requests/r-1/decision", expect.anything());

    fireEvent.change(screen.getByLabelText("Note for Ravi Kumar"), { target: { value: "Manager on medical leave" } });
    fireEvent.click(screen.getByRole("button", { name: "Override: approve" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/leave/requests/r-1/decision", {
      method: "POST", body: { decision: "approve", note: "Manager on medical leave" }
    }));
    expect(mocks.toast.success).toHaveBeenCalledWith("Ravi Kumar's CL approved (recorded as an HR override).");
  });

  it("lets a colleague decide on a manager's behalf and hand over approvals", async () => {
    const delegated = { ...request, can_decide: true, decide_as: "delegate", on_behalf_of: "Vikram Shah", waiting_for: "Vikram Shah (reporting manager)" };
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/me/leave/types") return Promise.resolve([casual]);
      if (path.startsWith("/me/leave/balances")) return Promise.resolve([balance]);
      if (path.startsWith("/me/leave/requests")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 100, counts: {} });
      if (path === "/me/profile") return Promise.resolve({ id: "e-9", direct_report_count: 2 });
      if (path.startsWith("/me/leave/team-requests?")) return Promise.resolve({ items: [delegated], total: 1, page: 1, page_size: 100, counts: {} });
      if (path === "/me/leave/delegates") return Promise.resolve([{ id: "e-5", name: "Meera Iyer" }]);
      if (path === "/me/leave/delegations" && options?.method === "POST") return Promise.resolve({});
      if (path === "/me/leave/delegations") return Promise.resolve([]);
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter><MyLeavePage /></MemoryRouter>);
    expect(await screen.findByText("On behalf of Vikram Shah")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();

    const form = screen.getByRole("form", { name: "Hand over my approvals" });
    await waitFor(() => expect(screen.getByRole("option", { name: "Meera Iyer" })).toBeInTheDocument());
    fireEvent.change(form.querySelector("select"), { target: { value: "e-5" } });
    const [from, to] = form.querySelectorAll('input[type="date"]');
    fireEvent.change(from, { target: { value: "2026-12-10" } });
    fireEvent.change(to, { target: { value: "2026-12-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Hand over" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/me/leave/delegations", {
      method: "POST", body: { delegate_employee_id: "e-5", start_date: "2026-12-10", end_date: "2026-12-20", note: null }
    }));
  });
});
