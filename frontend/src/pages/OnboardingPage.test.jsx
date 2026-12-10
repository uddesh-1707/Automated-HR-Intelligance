import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import OnboardingPage from "./OnboardingPage";

const mocks = vi.hoisted(() => ({
  apiRequest: vi.fn(),
  role: "recruiter",
  toast: { success: vi.fn(), error: vi.fn() }
}));
vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { role: mocks.role } }) }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));

const task = (id, title, owner, extra = {}) => ({
  task_id: id, title, owner, owner_label: { hr: "HR", it: "IT", manager: "Manager", new_joiner: "New joiner" }[owner],
  kind: "task", document_type: null, due_date: "2027-01-10", state: "pending", overdue: false, can_tick: true, can_skip: true,
  can_reopen: false, ...extra
});
const checklist = {
  id: "o-1", status: "in_progress", employee_id: "e-1", employee_name: "Ravi Kumar", employee_code: "EMP-0007",
  designation: "Workflow Engineer", department_name: "Engineering", manager_name: "Mira Shah", joining_date: "2027-01-12",
  template_name: "Default checklist", progress: { done: 1, total: 3 }, overdue: 1, has_account: false,
  tasks: [
    task("t2", "Upload your PAN card", "new_joiner", { kind: "document", document_type: "PAN", state: "submitted", can_tick: false }),
    task("t9", "Create the work email and prepare the laptop", "it", { overdue: true }),
    task("t1", "Set up your self-service account", "new_joiner", { kind: "account", state: "done", can_tick: false, can_skip: false, can_reopen: true })
  ]
};

describe("Onboarding page (HR)", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.role = "recruiter";
  });

  it("lists new joiners and ticks a task on the opened checklist", async () => {
    mocks.apiRequest.mockImplementation((path, options) => {
      if (path.startsWith("/onboarding?status=in_progress")) return Promise.resolve({ items: [{ id: "o-1", employee_id: "e-1", employee_name: "Ravi Kumar",
        employee_code: "EMP-0007", designation: "Workflow Engineer", joining_date: "2027-01-12", status: "in_progress", progress: { done: 1, total: 3 },
        overdue: 1, has_account: false }], total: 1 });
      if (path === "/onboarding/employee/e-1") return Promise.resolve({ onboarding: checklist });
      if (path === "/onboarding/o-1/tasks/t9/complete") {
        return Promise.resolve({ ...checklist, progress: { done: 2, total: 3 }, overdue: 0,
          tasks: checklist.tasks.map(t => t.task_id === "t9" ? { ...t, state: "done", can_tick: false, can_skip: false, overdue: false, done_by_name: "Rita" } : t) });
      }
      return Promise.reject(new Error(`unexpected ${path} ${options?.method}`));
    });
    render(<MemoryRouter initialEntries={["/onboarding"]}><OnboardingPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Ravi Kumar" }));
    expect(await screen.findByRole("heading", { name: "Ravi Kumar" })).toBeTruthy();
    expect(screen.getByText("Waiting for HR")).toBeTruthy();  // the PAN card was uploaded, not verified yet
    expect(screen.getByText(/1 of 3 tasks done · 1 overdue/)).toBeTruthy();
    // Document and account tasks tick themselves: no button for them.
    expect(screen.getAllByRole("button", { name: "Mark done" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/onboarding/o-1/tasks/t9/complete", { method: "POST", body: {} }));
    expect(await screen.findByText(/2 of 3 tasks done/)).toBeTruthy();
    expect(screen.getByText(/done by Rita/)).toBeTruthy();
  });

  it("shows templates read-only to HR who aren't administrators", async () => {
    mocks.apiRequest.mockImplementation(path => {
      if (path === "/onboarding/templates") return Promise.resolve([{ id: "default", name: "Default checklist", default: true, department_id: null, tasks: checklist.tasks }]);
      if (path === "/employees/departments") return Promise.resolve([]);
      return Promise.reject(new Error(path));
    });
    render(<MemoryRouter initialEntries={["/onboarding?view=templates"]}><OnboardingPage /></MemoryRouter>);
    expect(await screen.findByText("Default checklist")).toBeTruthy();
    expect(screen.getByText(/Only administrators change templates/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });
});
