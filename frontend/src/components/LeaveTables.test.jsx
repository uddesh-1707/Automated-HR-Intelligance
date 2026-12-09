import { cleanup, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { ApprovalTrail, formatDueAt } from "./LeaveTables";

describe("ApprovalTrail", () => {
  beforeEach(() => cleanup());

  it("shows when a level moves on as the IST day, not the UTC day", () => {
    // 20:00 UTC on 12 Dec is 01:30 IST on 13 Dec: the browser must not say "12 Dec".
    expect(formatDueAt("2026-12-12T20:00:00+00:00")).toMatch(/13 Dec.*01:30/);
    render(<ApprovalTrail steps={[{ kind: "manager", label: "Reporting manager", approver_name: "Ravi Kumar", status: "pending",
      due_at: "2026-12-12T20:00:00Z" }]} />);
    expect(screen.getByText(/moves on after 13 Dec.*01:30.*IST/)).toBeTruthy();
  });
});
