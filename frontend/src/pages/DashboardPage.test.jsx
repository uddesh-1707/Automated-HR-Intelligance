import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DashboardPage from "./DashboardPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

function mockApi(summary) {
  mocks.apiRequest.mockImplementation(path => {
    if (path === "/recruitment/dashboard/summary") return Promise.resolve(summary);
    if (path.startsWith("/interviews")) return Promise.resolve({ items: [], total: 0, page: 1, page_size: 5 });
    return Promise.reject(new Error(`unexpected ${path}`));
  });
}

describe("DashboardPage", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("shows the shares of all applications from the summary counts", async () => {
    mockApi({ total_applications: 8, needs_review: 2, in_interview: 4, open_jobs: 3 });
    render(<MemoryRouter><DashboardPage /></MemoryRouter>);
    const chart = await screen.findByRole("list", { name: "Applications by stage" });
    expect(within(chart).getByText("Waiting for review")).toBeInTheDocument();
    expect(within(chart).getByText("25% of all")).toBeInTheDocument();
    expect(within(chart).getByText("50% of all")).toBeInTheDocument();
    expect(screen.getByText("No upcoming interviews")).toBeInTheDocument();
  });

  it("shows an empty state instead of a chart when nobody has applied", async () => {
    mockApi({ total_applications: 0, needs_review: 0, in_interview: 0, open_jobs: 0 });
    render(<MemoryRouter><DashboardPage /></MemoryRouter>);
    expect(await screen.findByText("No applications yet")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Applications by stage" })).not.toBeInTheDocument();
  });
});
