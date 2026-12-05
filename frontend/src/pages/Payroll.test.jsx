import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PayrollPage from "./PayrollPage";
import MyPayslipsPage from "./MyPayslipsPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { email: "admin@example.com", role: "admin" } }) }));

const totals = { gross: 98200, deductions: 2000, net_pay: 96200, employer_cost: 100000, pf: 1800, esi: 0, professional_tax: 200, tds: 0 };
const slip = {
  id: "p-1", run_id: "run-1", month: "2026-11", status: "finalized", employee_id: "e-1", employee_code: "EMP-0002", full_name: "Ravi Kumar",
  tax_regime: "new", days_in_month: 30, employed_days: 30, paid_days: 30, lop_days: 0,
  structure: { annual_ctc: 1200000, monthly_ctc: 100000, basic: 50000, hra: 20000, special_allowance: 28200, gross: 98200, employer_pf: 1800, employer_esi: 0, esi_applicable: false },
  earnings: { basic: 50000, hra: 20000, special_allowance: 28200 }, gross_earnings: 98200,
  deductions: { pf: 1800, esi: 0, professional_tax: 200, tds: 0 }, total_deductions: 2000,
  employer_contributions: { pf: 1800, esi: 0 }, net_pay: 96200,
  tax_projection: { projected_annual_gross: 1178400, taxable_income: 1103400, annual_tax: 0, tds_paid_before: 0, months_remaining: 5 }, warnings: []
};
const run = {
  id: "run-1", month: "2026-11", status: "draft", employee_count: 1, totals, warnings: ["Ravi Kumar: no PAN on file, so TDS may be deducted at 20%."], skipped: [],
  created_at: "2026-12-02T04:00:00Z", calculated_at: "2026-12-02T04:00:00Z", finalized_at: null, finalized_by: null, payslips: [{ ...slip, status: "draft" }]
};

describe("Payroll pages", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-04T04:00:00Z"));
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("runs payroll for last month and finalizes only after warnings are acknowledged", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/payroll/runs" && options?.method === "POST") return Promise.resolve(run);
      if (path.startsWith("/payroll/runs?")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 24 });
      if (path === "/payroll/runs/run-1") return Promise.resolve(run);
      if (path === "/payroll/runs/run-1/finalize") return Promise.resolve({ ...run, status: "finalized", finalized_at: "2026-12-04T05:00:00Z", finalized_by: "admin@example.com" });
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    render(<MemoryRouter initialEntries={["/payroll"]}><PayrollPage /></MemoryRouter>);
    expect(await screen.findByText("No payroll runs yet")).toBeInTheDocument();
    expect(screen.getByLabelText("Payroll month")).toHaveValue("2026-11");

    fireEvent.click(screen.getByRole("button", { name: "Run payroll" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/payroll/runs", { method: "POST", body: { month: "2026-11" } }));
    expect(await screen.findByText(/no PAN on file/)).toBeInTheDocument();
    expect(screen.getByText("Ravi Kumar")).toBeInTheDocument();

    const finalize = screen.getByRole("button", { name: "Finalize" });
    expect(finalize).toBeDisabled();
    fireEvent.click(screen.getByLabelText("I have checked these warnings"));
    fireEvent.click(finalize);
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/payroll/runs/run-1/finalize", { method: "POST", body: { acknowledge_warnings: true } }));
    expect(await screen.findByText("Finalized")).toBeInTheDocument();
  });

  it("shows an employee their payslip and downloads the PDF", async () => {
    const blob = new Blob(["%PDF"], { type: "application/pdf" });
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path.startsWith("/me/payslips?")) return Promise.resolve({ items: [slip], total: 1, page: 1, page_size: 24 });
      if (path === "/me/payslips/p-1/pdf" && options?.responseType === "blob") return Promise.resolve(blob);
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    URL.createObjectURL = vi.fn(() => "blob:payslip");
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<MemoryRouter><MyPayslipsPage /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "November 2026" })).toBeInTheDocument();
    expect(screen.getAllByText("₹96,200").length).toBeGreaterThan(0);
    expect(screen.getByText("Income tax (TDS)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Download PDF" }));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledWith(blob));
    expect(click).toHaveBeenCalled();
    expect(mocks.toast.error).not.toHaveBeenCalled();
  });
});
