import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { JobScreeningPanel, ScreeningSummary } from "./Screening";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("./Toast", () => ({ useToast: () => mocks.toast }));

const screening = {
  match: 82.5, recommendation: "shortlist", summary: "Shows SQL reporting and Excel models.", strengths: ["SQL reports"],
  gaps: ["No Python project shown"], interview_questions: ["Which Python libraries have you used?"],
  experience_note: "Final-year student with one internship.", source: "ai", auto_screened_at: null, stale: false
};
const application = { id: "app-1", stage: "needs_review", candidate: { name: "Asha Rao" }, job: { id: "job-1" }, screening };

describe("Screening on the candidate page", () => {
  beforeEach(() => { cleanup(); vi.clearAllMocks(); });

  it("shows the match, the recommendation and interview questions, and accepts the recommendation", async () => {
    const updated = vi.fn();
    mocks.apiRequest.mockResolvedValueOnce({ moved_to_screening: 1 }).mockResolvedValueOnce({ ...application, stage: "screening" });
    render(<ScreeningSummary application={application} onUpdated={updated} />);
    expect(screen.getByText("82.5")).toBeTruthy();
    expect(screen.getByText("Recommended: shortlist")).toBeTruthy();
    expect(screen.getByText("Experience: Final-year student with one internship.")).toBeTruthy();
    expect(screen.getByText("Which Python libraries have you used?")).toBeTruthy();
    expect(screen.getByText(/written by the AI model/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Accept: move to Screening" }));
    await waitFor(() => expect(updated).toHaveBeenCalledWith(expect.objectContaining({ stage: "screening" })));
    expect(mocks.apiRequest).toHaveBeenCalledWith("/recruitment/jobs/job-1/screening/accept", { method: "POST", body: { application_ids: ["app-1"], expected: { "app-1": "shortlist" } } });
  });

  it("asks before rejecting, offers nothing to accept for 'review', and re-screens", async () => {
    window.confirm = vi.fn(() => false);
    const { rerender } = render(<ScreeningSummary application={{ ...application, screening: { ...screening, recommendation: "not_a_fit" } }} onUpdated={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Accept: reject" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(mocks.apiRequest).not.toHaveBeenCalled();

    const updated = vi.fn();
    rerender(<ScreeningSummary application={{ ...application, screening: { ...screening, recommendation: "review" } }} onUpdated={updated} />);
    expect(screen.queryByRole("button", { name: /Accept/ })).toBeNull();
    mocks.apiRequest.mockResolvedValueOnce({}).mockResolvedValueOnce(application);
    fireEvent.click(screen.getByRole("button", { name: "↻ Re-screen" }));
    await waitFor(() => expect(updated).toHaveBeenCalled());
    expect(mocks.apiRequest).toHaveBeenCalledWith("/recruitment/applications/app-1/screen", { method: "POST" });
  });

  it("says why a resume could not be screened", () => {
    render(<ScreeningSummary application={{ ...application, screening: null, processing_status: "failed", processing_error: "Resume parsing failed." }} onUpdated={vi.fn()} />);
    expect(screen.getByText("Not screened: Resume parsing failed.")).toBeTruthy();
  });
});

describe("Screening for a job", () => {
  beforeEach(() => { cleanup(); vi.clearAllMocks(); });

  const job = { id: "job-1", title: "Data Analyst", auto_screen: false, auto_screen_min_match: 70 };
  const ranked = {
    counts: { shortlist: 1, review: 1, not_a_fit: 1, pending: 0 }, waiting_to_accept: { shortlist: 1, not_a_fit: 1 },
    items: [
      { application_id: "a1", candidate_name: "Asha Rao", stage: "needs_review", screening },
      { application_id: "a2", candidate_name: "Ravi Kumar", stage: "needs_review", screening: { ...screening, match: 40, recommendation: "review" } },
      { application_id: "a3", candidate_name: "Kiran Patil", stage: "needs_review", screening: { ...screening, match: 5, recommendation: "not_a_fit" } }
    ]
  };

  it("ranks candidates, preselects what can be accepted and accepts only what is ticked", async () => {
    window.confirm = vi.fn(() => true);
    const changed = vi.fn();
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path.startsWith("/recruitment/jobs/job-1/screening?")) return Promise.resolve(ranked);
      if (path === "/recruitment/jobs/job-1/screening/accept") return Promise.resolve({ moved_to_screening: 1, rejected: 0, skipped: 0 });
      return Promise.reject(new Error(`Unexpected ${options?.method || "GET"} ${path}`));
    });
    render(<MemoryRouter><JobScreeningPanel job={job} onClose={vi.fn()} onChanged={changed} /></MemoryRouter>);
    expect(await screen.findByText("1 shortlist · 1 review · 1 not a fit")).toBeTruthy();
    expect(screen.getByLabelText("Select Asha Rao")).toBeChecked();
    expect(screen.getByLabelText("Select Kiran Patil")).toBeChecked();
    expect(screen.getByLabelText("Select Ravi Kumar")).toBeDisabled();  // "review" is HR's call on the candidate page
    // HR unticks the not-a-fit candidate: only the shortlist one is accepted, so there is nothing to confirm.
    fireEvent.click(screen.getByLabelText("Select Kiran Patil"));
    fireEvent.click(screen.getByRole("button", { name: "Accept 1 recommendation" }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(window.confirm).not.toHaveBeenCalled();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/recruitment/jobs/job-1/screening/accept", { method: "POST", body: { application_ids: ["a1"], expected: { a1: "shortlist" } } });
  });

  it("saves the auto-screen rule", async () => {
    const saved = vi.fn();
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path.startsWith("/recruitment/jobs/job-1/screening?")) return Promise.resolve({ ...ranked, items: [] });
      if (path === "/recruitment/jobs/job-1" && options?.method === "PATCH") return Promise.resolve({ ...job, ...options.body });
      return Promise.reject(new Error(`Unexpected ${options?.method || "GET"} ${path}`));
    });
    render(<MemoryRouter><JobScreeningPanel job={job} onClose={vi.fn()} onJobSaved={saved} /></MemoryRouter>);
    const form = await screen.findByRole("form", { name: "Auto-screen rule" });
    fireEvent.click(within(form).getByRole("checkbox"));
    fireEvent.change(within(form).getByLabelText("Minimum match (%)"), { target: { value: "75" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save rule" }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(expect.objectContaining({ auto_screen: true, auto_screen_min_match: 75 })));
    expect(mocks.toast.success).toHaveBeenCalledWith("Applications matching 75% or more now move to Screening automatically.");
  });

  it("does not offer the rule for a closed job", async () => {
    mocks.apiRequest.mockResolvedValue({ ...ranked, items: [] });
    render(<MemoryRouter><JobScreeningPanel job={{ ...job, status: "closed" }} onClose={vi.fn()} /></MemoryRouter>);
    expect(await screen.findByText(/This job is closed/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Auto-screen rule" })).toBeNull();
  });
});
