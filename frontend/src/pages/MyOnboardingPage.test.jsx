import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import MyOnboardingPage from "./MyOnboardingPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));

const base = { kind: "task", document_type: null, document_name: null, due_date: "2027-01-10", state: "pending", overdue: false,
  can_tick: false, can_skip: false, can_reopen: false };
const own = {
  id: "o-1", status: "in_progress", employee_name: "Ravi Kumar", joining_date: "2027-01-12", progress: { done: 0, total: 2 }, overdue: 0,
  tasks: [
    { ...base, task_id: "t2", title: "Upload your PAN card", owner: "new_joiner", owner_label: "New joiner", kind: "document", document_type: "PAN", document_name: "PAN card" },
    { ...base, task_id: "t8", title: "Read the employee handbook", owner: "new_joiner", owner_label: "New joiner", can_tick: true }
  ]
};
const team = [{
  id: "o-2", status: "in_progress", employee_name: "Neha Joshi", joining_date: "2027-02-01", progress: { done: 3, total: 15 }, overdue: 0,
  tasks: [
    { ...base, task_id: "t14", title: "Plan the first week and introduce the team", owner: "manager", owner_label: "Manager", can_tick: true },
    { ...base, task_id: "t11", title: "Share the appointment letter", owner: "hr", owner_label: "HR" }
  ]
}];

describe("My onboarding page", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("uploads a document for its task and ticks the new joiner's own task", async () => {
    mocks.apiRequest.mockImplementation(path => Promise.resolve(path === "/me/onboarding" ? { onboarding: own, team: [] } : {}));
    render(<MyOnboardingPage />);
    expect(await screen.findByRole("heading", { name: /Welcome aboard/ })).toBeTruthy();
    const file = new File(["%PDF-1.4"], "pan.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText("Upload PAN card"), { target: { files: [file] } });
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/me/documents", expect.objectContaining({ method: "POST" })));
    const body = mocks.apiRequest.mock.calls.find(([path]) => path === "/me/documents")[1].body;
    expect(body.get("type")).toBe("PAN");
    expect(body.get("file").name).toBe("pan.pdf");

    fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/me/onboarding/o-1/tasks/t8/complete", { method: "POST", body: {} }));
  });

  it("shows a manager only their own tasks for each new joiner", async () => {
    mocks.apiRequest.mockImplementation(() => Promise.resolve({ onboarding: null, team }));
    render(<MyOnboardingPage />);
    expect(await screen.findByText("Tasks for you as their manager")).toBeTruthy();
    expect(screen.getByText("Plan the first week and introduce the team")).toBeTruthy();
    expect(screen.queryByText("Share the appointment letter")).toBeNull();
  });
});
