import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import OfferPage from "./OfferPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

const offer = {
  code: "OFR-0001", version: 1, status: "sent", candidate_name: "Asha Patil", company_name: "Acme",
  position_title: "Workflow Engineer", department: "Engineering", joining_date: "2027-01-15", annual_ctc: 1200000,
  salary: { basic: 50000, hra: 20000, special_allowance: 28200, gross: 98200, employer_pf: 1800, employer_esi: 0, monthly_ctc: 100000 },
  expires_at: "2026-12-17T18:29:59Z", notes: null, response: null
};

function open(token = "secret-token") {
  render(<MemoryRouter initialEntries={[`/offer?token=${token}`]}><OfferPage /></MemoryRouter>);
}

describe("Offer page (candidate link)", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("shows the offer and accepts it with the typed name, sending the token only in the body", async () => {
    mocks.apiRequest.mockImplementation((path, options) => Promise.resolve(path.endsWith("/respond")
      ? { ...offer, status: "accepted", response: { decision: "accept", signed_name: options.body.signed_name } } : offer));
    open();
    expect(await screen.findByRole("heading", { name: "Workflow Engineer" })).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/public/offers/view", { method: "POST", body: { token: "secret-token" } });
    expect(screen.getByText("₹12,00,000")).toBeTruthy();

    const submit = screen.getByRole("button", { name: "Accept the offer" });
    expect(submit.disabled).toBe(true);  // nothing is sent until the candidate chooses
    fireEvent.click(screen.getByLabelText("I accept this offer"));
    fireEvent.change(screen.getByLabelText("Type your full name to sign"), { target: { value: "Asha Patil" } });
    fireEvent.click(screen.getByRole("button", { name: "Accept the offer" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/public/offers/respond", {
      method: "POST", body: { token: "secret-token", decision: "accept", signed_name: "Asha Patil" }
    }));
    expect(await screen.findByText(/You accepted this offer as Asha Patil/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept the offer" })).toBeNull();
  });

  it("explains a link that no longer works", async () => {
    mocks.apiRequest.mockRejectedValue(new Error("This offer link isn't valid. It may have been replaced by a newer one."));
    open("old-token");
    expect(await screen.findByText(/replaced by a newer one/)).toBeTruthy();
  });
});
