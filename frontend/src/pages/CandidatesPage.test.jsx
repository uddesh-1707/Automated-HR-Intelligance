import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CandidatesPage from "./CandidatesPage";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn(), toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../components/Toast", () => ({ useToast: () => mocks.toast }));

const draft = {
  id: "job-1", title: "QA Lead", department: null, description: null, responsibilities: [], required_skills: [], preferred_skills: [],
  minimum_experience: null, maximum_experience: null, deadline: null, timezone: "Asia/Kolkata", status: "draft", public_url: null, application_count: 0
};

function serve(extra = () => undefined) {
  mocks.apiRequest.mockImplementation((path, options) => {
    const handled = extra(path, options);
    if (handled) return handled;
    if (path.startsWith("/recruitment/applications?")) return Promise.resolve({ items: [], total: 0 });
    if (path === "/recruitment/jobs") return Promise.resolve([draft]);
    return Promise.reject(new Error(`Unexpected ${options?.method || "GET"} ${path}`));
  });
}

describe("Recruitment page jobs", () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("edits a draft job and sends only the changed fields", async () => {
    serve((path, options) => {
      if (path === "/recruitment/jobs/job-1" && options?.method === "PATCH") {
        return Promise.resolve({ ...draft, ...options.body });
      }
    });
    render(<MemoryRouter><CandidatesPage /></MemoryRouter>);
    const card = (await screen.findByRole("heading", { name: "QA Lead" })).closest("article");
    // No applications: shortlisting is not offered yet.
    expect(within(card).getByRole("button", { name: "Shortlist resumes" })).toBeDisabled();

    fireEvent.click(within(card).getByRole("button", { name: "Edit details" }));
    const form = screen.getByRole("form", { name: "Edit job" });
    expect(within(form).getByLabelText("Job title")).toHaveValue("QA Lead");
    fireEvent.change(within(form).getByPlaceholderText("Describe the role and what success looks like"), { target: { value: "Own test strategy." } });
    fireEvent.change(within(form).getByPlaceholderText("Python, distributed systems"), { target: { value: "Selenium, Pytest" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(mocks.toast.success).toHaveBeenCalledWith('"QA Lead" updated.'));
    const patch = mocks.apiRequest.mock.calls.find(([, options]) => options?.method === "PATCH");
    expect(patch[1].body).toEqual({ description: "Own test strategy.", required_skills: ["Selenium", "Pytest"] });
    // The editor closes; new jobs are created in the HR assistant, not here.
    expect(screen.queryByRole("form", { name: "Edit job" })).toBeNull();
    expect(screen.getByRole("link", { name: "Open HR assistant" })).toHaveAttribute("href", "/assistant");
  });

  it("has no create form: new jobs come from the HR assistant", async () => {
    serve();
    render(<MemoryRouter><CandidatesPage /></MemoryRouter>);
    await screen.findByRole("heading", { name: "QA Lead" });
    expect(screen.queryByRole("form")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save as draft" })).toBeNull();
    expect(screen.getByText(/Ask the HR assistant/)).toBeInTheDocument();
  });

  it("cancels an edit without saving", async () => {
    serve();
    render(<MemoryRouter><CandidatesPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Edit details" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("form", { name: "Edit job" })).toBeNull();
    expect(screen.queryByLabelText("Job title")).toBeNull();
    expect(mocks.apiRequest.mock.calls.some(([, options]) => options?.method === "PATCH")).toBe(false);
  });
});
