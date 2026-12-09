import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AgentChat from "./AgentChat";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));

vi.mock("../services/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { id: "u-1", role: "recruiter" } }) }));

const chats = {
  items: [
    { id: "c-2", title: "Who should I shortlist for Data Analyst", specialist: "recruitment", created_at: "2026-12-09T05:00:00Z", updated_at: "2026-12-09T06:00:00Z" },
    { id: "c-1", title: "Pending leave requests", specialist: "time", created_at: "2026-12-08T05:00:00Z", updated_at: "2026-12-08T05:00:00Z" }
  ],
  total: 2, page: 1, page_size: 30
};

const proposal = {
  id: "act-9", tool: "accept_screening", domain: "recruitment", status: "executed", summary: "Move 2 candidates to Screening",
  created_at: "2026-12-09T05:00:00Z", expires_at: "2026-12-09T05:30:00Z"
};

const saved = {
  id: "c-2", title: "Who should I shortlist for Data Analyst", specialist: "recruitment",
  created_at: "2026-12-09T05:00:00Z", updated_at: "2026-12-09T06:00:00Z",
  messages: [
    { role: "user", content: "Who should I shortlist for Data Analyst", at: "2026-12-09T05:00:00Z", actions: [], plan_ids: [] },
    { role: "assistant", content: "Shortlist **Uddesh** (82%).", at: "2026-12-09T05:00:01Z", specialist: "recruitment", actions: [proposal], plan_ids: [] }
  ]
};

function respond(routes) {
  mocks.apiRequest.mockImplementation((path, options = {}) => {
    const key = `${options.method || "GET"} ${path.split("?")[0]}`;
    const handler = routes[key];
    if (handler === undefined) return Promise.reject(new Error(`unexpected ${key}`));
    return typeof handler === "function" ? Promise.resolve().then(() => handler(path, options)) : Promise.resolve(handler);
  });
}

describe("AgentChat history", () => {
  beforeEach(() => { cleanup(); vi.resetAllMocks(); localStorage.clear(); });

  it("lists past chats and reopens one with its cards, then carries on in it", async () => {
    respond({
      "GET /agent/conversations": chats,
      "GET /agent/conversations/c-2": saved,
      "POST /agent/chat": { conversation_id: "c-2", reply: "Done.", domain: "recruitment", specialist: "recruitment", mode: "rules", actions: [], tool_calls: [] }
    });
    render(<AgentChat isHr history />);
    fireEvent.click(await screen.findByRole("button", { name: "Open chat Who should I shortlist for Data Analyst" }));

    expect(await screen.findByText("Uddesh", { selector: "strong" })).toBeTruthy();  // **bold** is shown as bold, not asterisks
    expect(screen.getByText(proposal.summary)).toBeTruthy();
    expect(localStorage.getItem("hrms_assistant_chat:u-1")).toBe("c-2");

    fireEvent.change(screen.getByLabelText("Message the HR assistant"), { target: { value: "and for the trainee role?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Done.");
    expect(mocks.apiRequest).toHaveBeenCalledWith("/agent/chat", { method: "POST", body: { message: "and for the trainee role?", conversation_id: "c-2" } });
  });

  it("reopens the chat that was open before a reload, and forgets one that was deleted", async () => {
    localStorage.setItem("hrms_assistant_chat:u-1", "c-2");
    respond({ "GET /agent/conversations": chats, "GET /agent/conversations/c-2": saved });
    render(<AgentChat isHr history />);
    expect(await screen.findByText(proposal.summary)).toBeTruthy();
    cleanup();

    localStorage.setItem("hrms_assistant_chat:u-1", "gone");
    respond({
      "GET /agent/conversations": chats,
      "GET /agent/conversations/gone": () => { throw Object.assign(new Error("Conversation not found."), { status: 404 }); }
    });
    render(<AgentChat isHr history />);
    await waitFor(() => expect(localStorage.getItem("hrms_assistant_chat:u-1")).toBeNull());
    expect(screen.queryByText("That chat no longer exists.")).toBeNull();  // nothing to report: a fresh chat
  });

  it("renames, searches and deletes chats", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    respond({
      "GET /agent/conversations": path => (path.includes("q=leave") ? { ...chats, items: [chats.items[1]], total: 1 } : chats),
      "PATCH /agent/conversations/c-1": { ...chats.items[1], title: "Leave queue" },
      "DELETE /agent/conversations/c-2": null
    });
    render(<AgentChat isHr history />);
    fireEvent.click(await screen.findByRole("button", { name: "Rename Pending leave requests" }));
    fireEvent.change(screen.getByLabelText("Chat name"), { target: { value: "Leave queue" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("button", { name: "Open chat Leave queue" })).toBeTruthy();
    expect(mocks.apiRequest).toHaveBeenCalledWith("/agent/conversations/c-1", { method: "PATCH", body: { title: "Leave queue" } });

    fireEvent.click(screen.getByRole("button", { name: "Delete Who should I shortlist for Data Analyst" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Open chat Who should I shortlist for Data Analyst" })).toBeNull());
    expect(mocks.apiRequest).toHaveBeenCalledWith("/agent/conversations/c-2", { method: "DELETE" });

    fireEvent.change(screen.getByLabelText("Search chats"), { target: { value: "leave" } });
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalledWith("/agent/conversations?page=1&page_size=30&q=leave"));
  });

  it("shows the history inside the floating panel on request", async () => {
    respond({ "GET /agent/conversations": chats });
    render(<AgentChat floating history onClose={() => {}} />);
    expect(screen.queryByLabelText("Chat history")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    expect(await screen.findByRole("button", { name: "Open chat Pending leave requests" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
    expect(screen.queryByLabelText("Chat history")).toBeNull();
  });

  it("shows the chat clicked last when an earlier one answers later", async () => {
    let finishFirst;
    respond({
      "GET /agent/conversations": chats,
      "GET /agent/conversations/c-2": () => new Promise(resolve => { finishFirst = () => resolve(saved); }),
      "GET /agent/conversations/c-1": { ...saved, id: "c-1", title: "Pending leave requests", messages: [
        { role: "assistant", content: "2 requests are waiting.", at: "2026-12-08T05:00:00Z", specialist: "time", actions: [], plan_ids: [] }] }
    });
    render(<AgentChat isHr history />);
    fireEvent.click(await screen.findByRole("button", { name: "Open chat Who should I shortlist for Data Analyst" }));
    await waitFor(() => expect(finishFirst).toBeTypeOf("function"));
    fireEvent.click(screen.getByRole("button", { name: "Open chat Pending leave requests" }));
    await screen.findByText("2 requests are waiting.");
    finishFirst();
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(screen.queryByText(proposal.summary)).toBeNull();
    expect(localStorage.getItem("hrms_assistant_chat:u-1")).toBe("c-1");
  });

  it("drops a reply that arrives after New chat, and keeps older loaded chats in the list after sending", async () => {
    let finish;
    respond({
      "GET /agent/conversations": chats,
      "GET /agent/conversations/c-2": saved,
      "POST /agent/chat": () => new Promise(resolve => { finish = resolve; })
    });
    render(<AgentChat isHr history />);
    fireEvent.click(await screen.findByRole("button", { name: "Open chat Who should I shortlist for Data Analyst" }));
    await screen.findByText(proposal.summary);
    fireEvent.change(screen.getByLabelText("Message the HR assistant"), { target: { value: "and the trainee role?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.getByRole("button", { name: "Open chat Pending leave requests" }).disabled).toBe(true);  // wait for the reply first
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await waitFor(() => expect(finish).toBeTypeOf("function"));
    finish({ conversation_id: "c-2", reply: "Late answer.", domain: "recruitment", specialist: "recruitment", mode: "rules", actions: [], tool_calls: [] });
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeTruthy());
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(screen.queryByText("Late answer.")).toBeNull();
    expect(localStorage.getItem("hrms_assistant_chat:u-1")).toBeNull();

    // Sending in a chat moves it to the top without reloading the list.
    respond({ "GET /agent/conversations": chats, "POST /agent/chat": { conversation_id: "c-1", reply: "Two.", domain: "leave", specialist: "time", mode: "rules", actions: [], tool_calls: [] } });
    const listCalls = mocks.apiRequest.mock.calls.length;
    fireEvent.change(screen.getByLabelText("Message the HR assistant"), { target: { value: "Pending leave requests" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Two.");
    const names = screen.getAllByRole("button", { name: /^Open chat/ }).map(button => button.getAttribute("aria-label"));
    expect(names).toEqual(["Open chat Pending leave requests", "Open chat Who should I shortlist for Data Analyst"]);
    expect(mocks.apiRequest.mock.calls.slice(listCalls).map(call => call[0])).toEqual(["/agent/chat"]);
  });
});
