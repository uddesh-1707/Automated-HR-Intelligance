import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ApplicationStatusPage from "./ApplicationStatusPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

const status = {
  candidate_first_name: "Asha", job_title: "Workflow Engineer", location: "Pune", company_name: "Acme",
  applied_on: "2026-12-01", status: "interview", title: "Interviews",
  message: "You're in the interview stage. Interviews booked for you are listed below.",
  steps: [
    { key: "applied", label: "Applied", state: "done" }, { key: "review", label: "Review", state: "done" },
    { key: "interviews", label: "Interviews", state: "current" }, { key: "offer", label: "Offer", state: "upcoming" },
    { key: "decision", label: "Decision", state: "upcoming" },
  ],
  upcoming_interviews: [{ round: "HR Round", type: "hr", duration_minutes: 30, date: "2030-01-15", time: "11:00", timezone: "Asia/Kolkata" }],
  interviews_completed: 1, offer: null, contact_email: "hiring@acme.test", updated_at: "2026-12-05",
};

function open(path = "/application-status?token=secret-token") {
  render(<MemoryRouter initialEntries={[path]}><ApplicationStatusPage /></MemoryRouter>);
}

describe("Application status page (candidate link)", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("shows the current step and booked interviews, sending the token only in the body", async () => {
    mocks.apiRequest.mockResolvedValue(status);
    open();
    expect(await screen.findByRole("heading", { name: "Workflow Engineer" })).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/recruitment/public/application-status", { method: "POST", body: { token: "secret-token" } });
    expect(screen.getByText("Interviews", { selector: "b" })).toBeTruthy();
    const current = screen.getByRole("listitem", { current: "step" });
    expect(current.textContent).toContain("Interviews");
    expect(screen.getByText("HR Round")).toBeTruthy();
    expect(screen.getByText(/11:00 \(Asia\/Kolkata\) · 30 min/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "hiring@acme.test" })).toBeTruthy();
  });

  it("explains an invalid or missing link", async () => {
    mocks.apiRequest.mockRejectedValue(new Error("This status link isn't valid."));
    open();
    expect(await screen.findByText("This status link isn't valid.")).toBeTruthy();
    cleanup();
    open("/application-status");
    expect(screen.getByText(/missing its code/)).toBeTruthy();
  });
});
