import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AgentChat from "./AgentChat";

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
});
