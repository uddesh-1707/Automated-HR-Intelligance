import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AgentChat, { AssistantText, specialistLabel } from "./AgentChat";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));

const proposal = {
  id: "act-1", tool: "apply_leave", domain: "leave", status: "proposed",
  summary: "Apply for Casual Leave on 2026-12-10: 1 working day. Reason: family function",
  created_at: "2026-12-05T10:00:00Z", expires_at: "2026-12-05T10:30:00Z"
};

function ask(text) {
  fireEvent.change(screen.getByLabelText("Message the HR assistant"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

describe("AssistantText", () => {
  it("shows the model's markdown tables and lists as tables and lists, never as HTML", () => {
    const reply = [
      "Here are the **pending** requests:",
      "",
      "| Employee | Type | Dates |",
      "|---|---|---|",
      "| Meera Iyer | LWP | 9–13 Dec |",
      "| Asha Rao | `CL` | 15 Dec |",
      "",
      "- Waiting for HR",
      "- <img src=x onerror=alert(1)> stays text",
      "1. Open the Leave page"
    ].join("\n");
    const { container } = render(<AssistantText text={reply} />);
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.getAllByRole("columnheader").map(cell => cell.textContent)).toEqual(["Employee", "Type", "Dates"]);
    expect(screen.getAllByRole("row")).toHaveLength(3);
    expect(screen.getByText("pending", { selector: "strong" })).toBeTruthy();
    expect(screen.getByText("CL", { selector: "code" })).toBeTruthy();
    expect(container.querySelectorAll("ul li")).toHaveLength(2);
    expect(container.querySelectorAll("ol li")).toHaveLength(1);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).not.toContain("|---|");
  });
});

describe("AgentChat", () => {
  beforeEach(() => { cleanup(); vi.resetAllMocks(); });

  it("shows the reply and runs a suggested change only after Confirm", async () => {
    const changed = vi.fn();
    window.addEventListener("hrms:data-changed", changed);
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-1", reply: "Here is your request. Press Confirm.", domain: "leave", mode: "rules", actions: [proposal], tool_calls: [] })
      .mockResolvedValueOnce({ ...proposal, status: "executed" });

    render(<AgentChat />);
    ask("Apply CL on 10 Dec because of a family function");
    expect(await screen.findByText("Here is your request. Press Confirm.")).toBeTruthy();
    expect(screen.getByText(proposal.summary)).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledTimes(1);
    expect(mocks.apiRequest).toHaveBeenCalledWith("/agent/chat", { method: "POST", body: { message: "Apply CL on 10 Dec because of a family function", conversation_id: null } });

    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.getByText("Done.")).toBeTruthy());
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/agent/actions/act-1/confirm", { method: "POST" });
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(changed).toHaveBeenCalled();
    window.removeEventListener("hrms:data-changed", changed);
  });

  it("says a job draft takes a while and that a slow answer is still coming", async () => {
    let finish;
    mocks.apiRequest.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    render(<AgentChat />);
    ask("Create a job for Data Analyst");
    expect(screen.getByRole("status").textContent).toContain("Drafting the job posting");
    finish({ conversation_id: "c-2", reply: "Drafted.", domain: "recruitment", mode: "llm", actions: [], tool_calls: [] });
    await screen.findByText("Drafted.");
    expect(screen.queryByRole("status")).toBeNull();

    vi.useFakeTimers();
    try {
      mocks.apiRequest.mockReturnValueOnce(new Promise(() => {}));
      ask("How many people work here?");
      expect(screen.getByRole("status").textContent).toContain("Thinking");
      await vi.advanceTimersByTimeAsync(8000);
      expect(screen.getByRole("status").textContent).toContain("Still working");
    } finally {
      vi.useRealTimers();
    }
  });

  it("cancels a suggestion, keeps the conversation and shows errors", async () => {
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-9", reply: "Check you in?", domain: "attendance", mode: "rules", actions: [{ ...proposal, id: "act-2", summary: "Check you in" }], tool_calls: [] })
      .mockResolvedValueOnce({ ...proposal, id: "act-2", summary: "Check you in", status: "cancelled" })
      .mockRejectedValueOnce(Object.assign(new Error("The HR assistant is turned off."), { status: 503 }));

    render(<AgentChat />);
    ask("check in");
    await screen.findByText("Check you in?");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByText("CANCELLED")).toBeTruthy());
    expect(mocks.apiRequest).toHaveBeenCalledWith("/agent/actions/act-2/cancel", { method: "POST" });

    ask("hello again");
    expect(await screen.findByText("The HR assistant is turned off.")).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/agent/chat", { method: "POST", body: { message: "hello again", conversation_id: "c-9" } });
  });

  it("labels a reply answered by several specialists and the ones they asked", async () => {
    expect(specialistLabel("recruitment+time", ["people"])).toBe("Recruitment + Leave and attendance · asked People");
    expect(specialistLabel("payroll")).toBe("Payroll");
    mocks.apiRequest.mockResolvedValueOnce({
      conversation_id: "c-20", reply: "**Recruitment:** Press Confirm.\n\n**Leave and attendance:** Nobody is away.",
      domain: "leave", specialist: "recruitment+time", specialists: ["recruitment", "time"], consulted: ["people"],
      mode: "llm", actions: [], plans: [], tool_calls: []
    });
    render(<AgentChat isHr />);
    ask("reject Ravi and who is on leave today");
    expect(await screen.findByText("Recruitment + Leave and attendance · asked People")).toBeTruthy();
  });

  it("names the specialist and books a scheduling plan only after HR confirms it", async () => {
    const plan = {
      plan_id: "plan-1", status: "awaiting_confirmation", job_title: "Workflow Engineer",
      round: { name: "Technical Interview 2", required_interviewers: [] }, timezone: "Asia/Kolkata",
      window_start: "2026-12-07T03:30:00Z", window_end: "2026-12-11T12:30:00Z",
      counts: { eligible: 1, awaiting_confirmation: 1, awaiting_evaluation: 0, unable_to_schedule: 0 },
      items: [{ application_id: "app-1", candidate_name: "Pallavi Ranamale", status: "awaiting_confirmation" }]
    };
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-3", reply: "Schedule plan saved for HR review.", domain: "recruitment", specialist: "recruitment", mode: "rules", actions: [], plans: [plan], tool_calls: [] })
      .mockResolvedValueOnce({ ...plan, status: "confirmed", counts: { ...plan.counts, awaiting_confirmation: 0, scheduled: 1 }, items: [{ ...plan.items[0], status: "scheduled" }] });

    render(<AgentChat isHr />);
    ask("schedule tech 2 for Pallavi");
    expect(await screen.findByText("Recruitment")).toBeTruthy();
    expect(screen.getByText(/Schedule proposal · Workflow Engineer · Technical Interview 2/)).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Confirm plan and book" }));
    await waitFor(() => expect(screen.getByText(/Pallavi Ranamale: scheduled/)).toBeTruthy());
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/interviews/scheduling-plans/plan-1/confirm", { method: "POST" });
    expect(screen.queryByRole("button", { name: "Confirm plan and book" })).toBeNull();
  });

  it("shows interview rounds the assistant set up, saves edits and shows the prepared schedule after Accept", async () => {
    const rounds = {
      id: "act-20", tool: "set_interview_rounds", domain: "recruitment", status: "proposed", editable: true,
      summary: "Set up 2 interview rounds for DevOps Engineer.", created_at: "2026-12-10T10:00:00Z", expires_at: "2026-12-10T10:30:00Z",
      args: {
        job: "job-1", job_title: "DevOps Engineer", schedule_after: true, assumed: ["rounds", "interviewers:0", "interviewers:1"],
        notes: ["Not suggested because of approved leave: Kiran Rao (2026-12-14 to 2026-12-16)."],
        rounds: [
          { name: "Technical round", interview_type: "technical", duration_minutes: 60, interviewers: ["meena@example.com"], interviewer_names: [], location: null, requires_hr: false },
          { name: "HR round", interview_type: "phone", duration_minutes: 30, interviewers: ["hr@example.com"], interviewer_names: [], location: null, requires_hr: true }
        ]
      }
    };
    const edited = { ...rounds, args: { ...rounds.args, rounds: [{ ...rounds.args.rounds[0], duration_minutes: 45 }, rounds.args.rounds[1]] } };
    const plan = {
      plan_id: "plan-7", status: "awaiting_confirmation", job_title: "DevOps Engineer", round: { name: "Technical round", required_interviewers: [] },
      timezone: "Asia/Kolkata", counts: { eligible: 1, awaiting_confirmation: 1, awaiting_evaluation: 0, unable_to_schedule: 0 },
      items: [{ application_id: "app-1", candidate_name: "Ravi Kumar", status: "awaiting_confirmation" }]
    };
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-20", reply: "I asked People and Leave and attendance.", domain: "recruitment", specialist: "recruitment",
        consulted: ["people", "time"], mode: "rules", actions: [rounds], plans: [], tool_calls: [] })
      .mockResolvedValueOnce(edited)
      .mockResolvedValueOnce({ ...edited, status: "executed", editable: false, args: null, result: { plan_id: "plan-7", note: "Rounds saved. Technical round schedule prepared." } })
      .mockResolvedValueOnce(plan);

    render(<AgentChat isHr />);
    ask("set up and schedule interviews for DevOps Engineer next week");
    const card = await screen.findByLabelText("Interview rounds");
    expect(screen.getByText("Recruitment · asked People, Leave and attendance")).toBeTruthy();
    expect(card.textContent).toContain("Technical round · 60 min · technical");
    expect(card.textContent).toContain("meena@example.com");
    expect(card.textContent).toContain("Kiran Rao");
    expect(card.querySelectorAll(".job-suggested").length).toBe(2);
    expect(card.textContent).toContain("Nothing is booked until you confirm it");

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Round 1 minutes"), { target: { value: "45" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.getByLabelText("Interview rounds").textContent).toContain("Technical round · 45 min"));
    expect(mocks.apiRequest.mock.calls[1][1].body.args.rounds[0]).toMatchObject({ duration_minutes: 45, interviewers: ["meena@example.com"] });

    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(await screen.findByText("Rounds saved. Technical round schedule prepared.")).toBeTruthy();
    expect(await screen.findByText(/Schedule proposal · DevOps Engineer · Technical round/)).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/interviews/scheduling-plans/plan-7");
    expect(screen.getByRole("button", { name: "Confirm plan and book" })).toBeTruthy();
  });

  it("shows a drafted job with every field, saves edits to the proposal and accepts it", async () => {
    const draft = {
      id: "act-9", tool: "create_job_draft", domain: "recruitment", status: "proposed", editable: true,
      summary: "Save the job posting \"QA Lead\" (Engineering) as a draft.",
      created_at: "2026-12-08T10:00:00Z", expires_at: "2026-12-08T10:30:00Z",
      args: {
        title: "QA Lead", department: "Engineering", description: "Own test strategy for the web platform.",
        responsibilities: ["Plan regression suites", "Automate UI tests"], required_skills: ["Selenium", "Pytest"],
        preferred_skills: ["Playwright"], minimum_experience: 4,
        deadline: "2027-01-07T18:29:00Z", timezone: "Asia/Kolkata", assumed: ["description", "responsibilities", "department", "deadline"]
      }
    };
    const edited = { ...draft, args: { ...draft.args, department: "Quality", assumed: ["description", "responsibilities", "deadline"] } };
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-9", reply: "I drafted the \"QA Lead\" job posting.", domain: "recruitment", specialist: "recruitment", mode: "rules", actions: [draft], plans: [], tool_calls: [] })
      .mockResolvedValueOnce(edited)
      .mockResolvedValueOnce({ ...edited, status: "executed", editable: false, args: null, summary: "Save the job posting \"QA Lead\" (Quality) as a draft." });

    render(<AgentChat isHr />);
    ask("create a job for QA Lead");
    const card = await screen.findByLabelText("Job posting draft");
    expect(card.textContent).toContain("Own test strategy for the web platform.");
    expect(card.textContent).toContain("Plan regression suites");
    expect(card.textContent).toContain("4+ years");
    expect(card.textContent).not.toContain("Maximum");
    expect(card.textContent).toContain("07 Jan 2027");
    expect(card.querySelectorAll(".job-suggested").length).toBe(4);
    expect(screen.getByRole("button", { name: "Accept" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reject" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Department or team"), { target: { value: "Quality" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.getByLabelText("Job posting draft").textContent).toContain("Quality"));
    // Only the changed field is sent; nothing is created yet.
    expect(mocks.apiRequest).toHaveBeenNthCalledWith(2, "/agent/actions/act-9", { method: "PATCH", body: { args: { department: "Quality" } } });

    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(screen.getByText(/Saved as a draft: publish it from/)).toBeTruthy());
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/agent/actions/act-9/confirm", { method: "POST" });
  });

  it("keeps one job draft card, on the newest reply, while the assistant asks its questions", async () => {
    const base = {
      id: "act-12", tool: "create_job_draft", domain: "recruitment", status: "proposed", editable: true, summary: "Save the job posting.",
      created_at: "2026-12-08T10:00:00Z", expires_at: "2026-12-08T10:30:00Z"
    };
    const args = { title: "QA Lead", department: null, description: null, responsibilities: [], required_skills: [], preferred_skills: [],
      minimum_experience: null, deadline: "2027-01-07T18:29:00Z", assumed: ["deadline"] };
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-12", reply: "Which team or department is the QA Lead role in?", domain: "recruitment", specialist: "recruitment", mode: "rules",
        actions: [{ ...base, awaiting: "department", args }], plans: [], tool_calls: [] })
      .mockResolvedValueOnce({ conversation_id: "c-12", reply: "Got it. What does the role involve?", domain: "recruitment", specialist: "recruitment", mode: "rules",
        actions: [{ ...base, awaiting: "description", args: { ...args, department: "Quality Assurance" } }], plans: [], tool_calls: [] });
    render(<AgentChat isHr />);
    ask("create a job for QA Lead");
    expect((await screen.findByLabelText("Job posting draft")).textContent).toContain("ANSWER THE QUESTION ABOVE");
    ask("Quality Assurance");
    await screen.findByText("Got it. What does the role involve?");
    const cards = screen.getAllByLabelText("Job posting draft");
    expect(cards).toHaveLength(1);
    expect(cards[0].textContent).toContain("Quality Assurance");
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/agent/chat", { method: "POST", body: { message: "Quality Assurance", conversation_id: "c-12" } });
  });

  it("rejecting a drafted job cancels the proposal", async () => {
    const draft = {
      id: "act-10", tool: "create_job_draft", domain: "recruitment", status: "proposed", editable: true, summary: "Save the job posting.",
      created_at: "2026-12-08T10:00:00Z", expires_at: "2026-12-08T10:30:00Z",
      args: { title: "QA Lead", department: null, description: null, responsibilities: [], required_skills: [], preferred_skills: [],
        minimum_experience: null, maximum_experience: null, deadline: null, timezone: "Asia/Kolkata", assumed: [] }
    };
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-10", reply: "Drafted.", domain: "recruitment", specialist: "recruitment", mode: "rules", actions: [draft], plans: [], tool_calls: [] })
      .mockResolvedValueOnce({ ...draft, status: "cancelled", editable: false, args: null });
    render(<AgentChat isHr />);
    ask("create a job for QA Lead");
    expect((await screen.findByLabelText("Job posting draft")).textContent).toContain("No description yet");
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(screen.queryByLabelText("Job posting draft")).toBeNull());
    expect(mocks.apiRequest).toHaveBeenLastCalledWith("/agent/actions/act-10/cancel", { method: "POST" });
  });

  it("closes the card when the server refuses Accept, instead of offering it again", async () => {
    // Found in review: a 422 from confirm (the action is failed on the server) left Accept on the card.
    const draft = {
      id: "act-11", tool: "create_job_draft", domain: "recruitment", status: "proposed", editable: true, summary: "Save the job posting.",
      created_at: "2026-12-08T10:00:00Z", expires_at: "2026-12-08T10:30:00Z",
      args: { title: "QA Lead", department: null, description: "Own testing.", responsibilities: [], required_skills: [], preferred_skills: [],
        minimum_experience: null, maximum_experience: null, deadline: null, timezone: "Asia/Kolkata", assumed: [] }
    };
    const refused = Object.assign(new Error("The application deadline must be in the future."), { status: 422 });
    mocks.apiRequest
      .mockResolvedValueOnce({ conversation_id: "c-11", reply: "Drafted.", domain: "recruitment", specialist: "recruitment", mode: "rules", actions: [draft], plans: [], tool_calls: [] })
      .mockRejectedValueOnce(refused);
    render(<AgentChat isHr />);
    ask("create a job for QA Lead");
    fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(screen.getByText("FAILED")).toBeTruthy());
    expect(screen.getByText("The application deadline must be in the future.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });
});
