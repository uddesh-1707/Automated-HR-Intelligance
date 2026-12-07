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

  it("shows recruiters who decides instead of approve buttons", async () => {
    const waiting = { ...request, can_decide: false, can_cancel: true };
    mocks.apiRequest.mockImplementation(path => {
      if (path.startsWith("/leave/requests?")) return Promise.resolve({ items: [waiting], total: 1, page: 1, page_size: 25, counts: { pending: 1, approved: 0, rejected: 0, cancelled: 0 } });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter initialEntries={["/leave"]}><LeavePage /></MemoryRouter>);
    expect(await screen.findByText("Waiting for the manager or an administrator")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  });
});
