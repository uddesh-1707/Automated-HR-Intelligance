import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DecisionSummary from "./DecisionSummary";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

const summary = {
  verdict: "ready_for_offer", next_step: "Every round is passed: decide on an offer.",
  rounds_passed: 2, rounds_total: 2, average_rating: 4.5, screening: { match: 82 },
  rounds: [
    { round_id: "r1", order: 1, name: "Technical", status: "completed", outcome: "passed", rating: 5, evaluation_source: "interviewer",
      evaluations: [{ interviewer_email: "lead@example.com", outcome: "passed", rating: 5, feedback: "Strong debugging." }] },
    { round_id: "r2", order: 2, name: "HR Round", status: "completed", outcome: "passed", rating: 4, evaluation_source: "hr",
      feedback: "Good culture fit.", evaluations: [] }
  ]
};

describe("Decision summary", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("brings every round's outcome and feedback together with the verdict", async () => {
    mocks.apiRequest.mockResolvedValue(summary);
    render(<DecisionSummary applicationId="app-1" />);
    expect(await screen.findByRole("heading", { name: "Ready for an offer decision" })).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/recruitment/applications/app-1/decision-summary");
    expect(screen.getByText("Every round is passed: decide on an offer.")).toBeTruthy();
    expect(screen.getByText("2/2").parentElement.textContent).toBe("2/2 rounds passed");
    expect(screen.getByText("82%")).toBeTruthy();
    expect(screen.getByText("Strong debugging.")).toBeTruthy();
    expect(screen.getByText("Good culture fit.")).toBeTruthy();
    expect(screen.getByText("Recorded by the interviewer")).toBeTruthy();
  });

  it("shows nothing for a job without interview rounds", async () => {
    mocks.apiRequest.mockResolvedValue({ ...summary, rounds: [], rounds_total: 0 });
    const { container } = render(<DecisionSummary applicationId="app-1" />);
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalled());
    expect(container.querySelector(".decision-summary")).toBeNull();
  });
});
