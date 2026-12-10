import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PipelineInbox from "./PipelineInbox";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("./Toast", () => ({ useToast: () => mocks.toast }));

const plan = {
  status: "awaiting_confirmation", plan_id: "plan-1", job_title: "Workflow Engineer", automatic: true,
  round: { name: "Technical Interview 2" }, timezone: "UTC",
  window_start: "2026-12-11T00:00:00Z", window_end: "2026-12-18T00:00:00Z",
  counts: { eligible: 1, scheduled: 0, awaiting_confirmation: 1, awaiting_evaluation: 0, unable_to_schedule: 0 },
  items: [{ application_id: "app-1", candidate_name: "Asha Patil", status: "awaiting_confirmation", starts_at: "2026-12-11T09:00:00Z" }]
};
const waiting = {
  plans: [{ plan_id: "plan-1" }],
  email_drafts: [{ email_log_id: "mail-1", application_id: "app-2", candidate_name: "Ravi Kumar", job_title: "Workflow Engineer", email_type: "rejection", subject: "An update on your Workflow Engineer application" }],
  ready_for_offer: [{ application_id: "app-3", candidate_name: "Meera Iyer", job_title: "Workflow Engineer", status: "Passed HR · all configured rounds passed" }],
  not_selected: []
};

describe("Waiting for you", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("shows what the pipeline prepared and books a plan only when HR confirms", async () => {
    let confirmed = false;
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/recruitment/pipeline/waiting") return Promise.resolve(confirmed ? { ...waiting, plans: [] } : waiting);
      if (path === "/interviews/scheduling-plans/plan-1") return Promise.resolve(confirmed ? { ...plan, status: "confirmed" } : plan);
      if (path === "/interviews/scheduling-plans/plan-1/confirm" && options?.method === "POST") {
        confirmed = true;
        return Promise.resolve({ status: "confirmed", counts: { scheduled: 1 } });
      }
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    const onBooked = vi.fn();
    render(<MemoryRouter><PipelineInbox highlightPlanId="plan-1" onBooked={onBooked} /></MemoryRouter>);

    expect(await screen.findByText(/Schedule proposal · Workflow Engineer · Technical Interview 2/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Waiting for you/ }).textContent).toContain("3");
    expect(screen.getByText("Review and send →").getAttribute("href")).toBe("/recruitment/app-2");
    expect(screen.getByText("Meera Iyer")).toBeTruthy();
    expect(mocks.apiRequest).not.toHaveBeenCalledWith("/interviews/scheduling-plans/plan-1/confirm", expect.anything());

    fireEvent.click(screen.getByRole("button", { name: "Confirm plan and book" }));
    await waitFor(() => expect(mocks.toast.success).toHaveBeenCalledWith("1 interview is booked."));
    expect(onBooked).toHaveBeenCalled();
    // Opened from the notification, the confirmed plan stays visible, without a confirm button.
    await waitFor(() => expect(screen.queryByRole("button", { name: "Confirm plan and book" })).toBeNull());
    expect(screen.getByText(/Schedule proposal/)).toBeTruthy();
  });

  it("offers to close a job whose openings are filled, after HR confirms", async () => {
    const filled = { job_id: "job-1", job_title: "Workflow Engineer", openings: 2, hired: 2, still_open: 1 };
    let closed = false;
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path === "/recruitment/pipeline/waiting") return Promise.resolve({ plans: [], email_drafts: [], ready_for_offer: [], not_selected: [], jobs_filled: closed ? [] : [filled] });
      if (path === "/recruitment/jobs/job-1/close" && options?.method === "POST") { closed = true; return Promise.resolve({}); }
      return Promise.reject(new Error(`Unexpected ${path}`));
    });
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(<MemoryRouter><PipelineInbox /></MemoryRouter>);
    expect(await screen.findByText(/2 of 2 hired · 1 application still open/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close job" }));
    expect(closed).toBe(false);  // HR said no
    fireEvent.click(screen.getByRole("button", { name: "Close job" }));
    await waitFor(() => expect(mocks.toast.success).toHaveBeenCalledWith("Workflow Engineer is closed."));
    confirmSpy.mockRestore();
  });

  it("shows nothing when nothing is waiting", async () => {
    mocks.apiRequest.mockResolvedValue({ plans: [], email_drafts: [], ready_for_offer: [], not_selected: [] });
    const { container } = render(<MemoryRouter><PipelineInbox /></MemoryRouter>);
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalled());
    expect(container.querySelector(".pipeline-inbox")).toBeNull();
  });
});
