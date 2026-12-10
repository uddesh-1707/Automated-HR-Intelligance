import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import OfferPanel from "./OfferPanel";

const mocks = vi.hoisted(() => ({
  apiRequest: vi.fn(),
  role: "recruiter",
  toast: { success: vi.fn(), error: vi.fn() }
}));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { role: mocks.role } }) }));
vi.mock("./Toast", () => ({ useToast: () => mocks.toast }));

const draft = {
  id: "offer-1", code: "OFR-0001", version: 1, status: "draft", status_text: "Draft", automatic: true,
  position_title: "Workflow Engineer", department: "Engineering", location: "Pune", employment_type: "Full time",
  joining_date: "2027-01-15", valid_days: 7, notes: null, pay_set: false,
  history: [{ action: "prepared_automatically", version: 1, at: "2026-12-10T10:00:00Z", by_name: null }]
};

describe("Offer panel", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.role = "recruiter";
  });

  it("lets HR complete and submit a draft without ever showing the pay", async () => {
    mocks.apiRequest.mockImplementation(path => Promise.resolve(path.endsWith("/submit")
      ? { ...draft, status: "pending_approval", status_text: "Waiting for an admin's approval" } : { offer: draft }));
    render(<OfferPanel applicationId="app-1" stage="interview" />);
    expect(await screen.findByRole("heading", { name: "Workflow Engineer" })).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/offers/application/app-1");
    expect(screen.queryByLabelText(/Annual CTC/)).toBeNull();
    expect(screen.getByText(/not set yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Send for approval" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/offers/offer-1/submit", { method: "POST", body: undefined }));
    expect(await screen.findByText("Waiting for an admin's approval")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send for approval" })).toBeNull();
  });

  it("shows administrators the salary breakdown and sends only the changed fields", async () => {
    mocks.role = "admin";
    const priced = { ...draft, status: "pending_approval", annual_ctc: 1200000, pf_applicable: true, pay_set: true,
      salary: { basic: 50000, hra: 20000, special_allowance: 28200, gross: 98200, employer_pf: 1800, employer_esi: 0, monthly_ctc: 100000 } };
    mocks.apiRequest.mockImplementation((path, options) => Promise.resolve(options?.method === "PATCH" ? { ...priced, annual_ctc: 1500000 } : { offer: priced }));
    render(<OfferPanel applicationId="app-1" stage="interview" />);
    expect(await screen.findByText("Salary breakdown (per month)")).toBeTruthy();
    expect(screen.getByText("₹98,200")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Annual CTC (₹)"), { target: { value: "1500000" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/offers/offer-1", { method: "PATCH", body: { annual_ctc: 1500000 } }));
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send back" })).toBeTruthy();
  });
});
