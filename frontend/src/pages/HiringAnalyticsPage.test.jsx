import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import HiringAnalyticsPage from "./HiringAnalyticsPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

const report = {
  date_from: "2026-09-12", date_to: "2026-12-10", job: null, applications: 4, open: 2, hired: 1, rejected: 1,
  stages: [
    { key: "applied", label: "Applied", count: 4, from_previous: null, of_applied: 100 },
    { key: "screening", label: "Screening", count: 3, from_previous: 75, of_applied: 75 },
    { key: "interview", label: "Interview", count: 2, from_previous: 66.7, of_applied: 50 },
    { key: "offer", label: "Offer", count: 1, from_previous: 50, of_applied: 25 },
    { key: "hired", label: "Hired", count: 1, from_previous: 100, of_applied: 25 },
  ],
  drop_off: [{ key: "applied", label: "Applied", rejected: 0 }, { key: "screening", label: "Screening", rejected: 0 },
             { key: "interview", label: "Interview", rejected: 1 }, { key: "offer", label: "Offer", rejected: 0 }],
  time_to_hire: { count: 1, median_days: 12.5, average_days: 12.5 },
  time_to_first_interview: { count: 2, median_days: 3, average_days: 3 },
  offers: { sent: 1, accepted: 1, declined: 0, expired: 0, waiting: 0, withdrawn: 0, acceptance_rate: 100 },
  sources: [{ key: "google_forms", label: "Google Forms", applications: 3, interviewed: 2, hired: 1, hire_rate: 33.3 }],
  jobs: [{ job_id: "j-1", title: "Workflow Engineer", status: "published", openings: 1, applications: 4, interviewed: 2, offers: 1, hired: 1, time_to_fill_days: 20 }],
};

describe("Hiring analytics page", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.apiRequest.mockImplementation(path => Promise.resolve(path === "/recruitment/jobs" ? [{ id: "j-1", title: "Workflow Engineer" }] : report));
  });

  it("shows the funnel, key figures and jobs, and filters by job", async () => {
    render(<MemoryRouter><HiringAnalyticsPage /></MemoryRouter>);
    expect(await screen.findByText("12.5 d")).toBeTruthy();
    expect(mocks.apiRequest.mock.calls.some(([path]) => path.startsWith("/recruitment/analytics?") && path.includes("date_from="))).toBe(true);
    expect(screen.getByText("100%")).toBeTruthy();
    expect(screen.getByText(/66.7% of previous/)).toBeTruthy();
    expect(screen.getByText("20 d")).toBeTruthy();
    expect(screen.getByText("Google Forms")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Workflow Engineer" }));
    await waitFor(() => expect(mocks.apiRequest.mock.calls.some(([path]) => path.includes("job_id=j-1"))).toBe(true));
  });

  it("says so when nothing was received", async () => {
    mocks.apiRequest.mockImplementation(path => Promise.resolve(path === "/recruitment/jobs" ? [] : {
      ...report, applications: 0, open: 0, hired: 0, rejected: 0, jobs: [], sources: [],
      time_to_hire: { count: 0, median_days: null, average_days: null }, offers: { ...report.offers, sent: 0, acceptance_rate: null },
    }));
    render(<MemoryRouter><HiringAnalyticsPage /></MemoryRouter>);
    expect(await screen.findByText("No applications were received in this period.")).toBeTruthy();
    expect(screen.getByText("No hires in this period")).toBeTruthy();
  });
});
